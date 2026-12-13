"""Deep Agent evidence explorer (WBS 3.9): the EvidenceExplorer port over an agent.

The agent may only read the masked documents of the one applicant named in the
request, through three read-only tools. It has no scoring, ranking, selection,
publishing, file system, network, shell or write capability. Whatever it
proposes is checked here (allowed document, verbatim quote) and still has to
pass the graph's ``usable_evidence`` and the domain ledger checks.

Budget (``ExplorationBudget``) is enforced here, not trusted to the agent:

- steps: every model call and every tool call counts as one step
- tokens: ``usage_metadata.total_tokens`` reported by the model, summed
- timeout: wall-clock limit around the whole exploration
- allowed tools: only the read-only tools below, and only those the budget lists

Exceeding a limit ends in ``BUDGET_EXHAUSTED``; a model, tool, prompt or scope
error ends in ``FAILED``. Notes are fixed strings: no document text, prompt text
or secrets. The agent itself is built by an injected factory (``AgentFactory``),
so tests run offline with fake models; ``sdk.deep_agent_factory`` builds it with
the Deep Agents SDK. Prompt text lives in Langfuse (``PromptProvider``).
"""

import asyncio
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain.agents.middleware.types import (
    AgentMiddleware,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    EvidenceRequest,
    ExplorationBudget,
    ExplorationStatus,
    ExplorationUsage,
)
from job_matching.application.ports import PromptProvider
from job_matching.domain.state import Document

LIST_DOCUMENTS = "list_documents"
READ_DOCUMENT = "read_document"
SEARCH_DOCUMENTS = "search_documents"
READ_ONLY_TOOLS = frozenset({LIST_DOCUMENTS, READ_DOCUMENT, SEARCH_DOCUMENTS})

# Lines returned by one search call. An implementation limit, not policy.
_MAX_SEARCH_LINES = 20

NOTE_DISABLED_TOOL = "budget allows a tool outside the read-only document tools"
NOTE_NO_TOOLS = "budget allows no document tool"
NOTE_DOCUMENT_UNAVAILABLE = "an allowed document is missing or not masked"
NOTE_PROMPT = "exploration prompt could not be loaded"
NOTE_SCOPE = "agent used a tool or document outside its scope"
NOTE_STEPS = "step limit reached"
NOTE_TOKENS = "token limit reached"
NOTE_TIMEOUT = "time limit reached"
NOTE_NO_USAGE = "model did not report token usage"
NOTE_ERROR = "model or tool error"
NOTE_NO_ANSWER = "agent returned no findings"
NOTE_NOTHING = "no evidence found"
NOTE_UNVERIFIED = "proposed evidence did not match the documents"


class MaskedDocumentSource(Protocol):
    """Masked documents of one applicant, looked up by reference.

    Returns ``None`` when the applicant has no such document. The explorer only
    asks for the request's own application ID and allowed references.
    """

    def get(self, application_id: str, document_ref: str) -> Document | None: ...


class AgentRunner(Protocol):
    async def ainvoke(
        self, input: dict[str, Any], config: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class AgentSpec:
    """Everything a factory needs to build one exploration's agent."""

    tools: tuple[BaseTool, ...]
    system_prompt: str | None
    middleware: tuple[AgentMiddleware, ...]
    response_format: type[BaseModel]


AgentFactory = Callable[[AgentSpec], AgentRunner]


class ProposedEvidence(BaseModel):
    """One passage the agent proposes. No grade, score or rank field."""

    model_config = ConfigDict(extra="forbid")

    document_ref: str = Field(min_length=1)
    quote: str = Field(min_length=1, description="Verbatim passage from the document")
    claim: str = Field(min_length=1, description="One factual statement, no grade")


class EvidenceProposal(BaseModel):
    """The agent's structured answer. An empty list means nothing was found."""

    model_config = ConfigDict(extra="forbid")

    evidence: list[ProposedEvidence] = []


class _Stop(Exception):
    """Ends an exploration with a fixed status and note."""

    def __init__(self, status: ExplorationStatus, note: str) -> None:
        super().__init__(note)
        self.status = status
        self.note = note


@dataclass
class _Session:
    """Counters and the first stop reason of one exploration."""

    budget: ExplorationBudget
    tools: frozenset[str]
    steps: int = 0
    tokens: int = 0
    stop: _Stop | None = None

    def halt(self, status: ExplorationStatus, note: str) -> _Stop:
        if self.stop is None:
            self.stop = _Stop(status, note)
        return self.stop

    def check(self) -> None:
        if self.stop is not None:
            raise self.stop

    def step(self) -> None:
        self.check()
        if self.steps >= self.budget.max_steps:
            raise self.halt(ExplorationStatus.BUDGET_EXHAUSTED, NOTE_STEPS)
        self.steps += 1

    def tool(self, name: str) -> None:
        if name not in self.tools:
            raise self.halt(ExplorationStatus.FAILED, NOTE_SCOPE)
        self.step()

    def model_used(self, messages: Sequence[BaseMessage]) -> None:
        answers = [m for m in messages if isinstance(m, AIMessage)]
        if not answers or any(m.usage_metadata is None for m in answers):
            raise self.halt(ExplorationStatus.FAILED, NOTE_NO_USAGE)
        self.tokens += sum(m.usage_metadata["total_tokens"] for m in answers)
        if self.tokens > self.budget.max_tokens:
            raise self.halt(ExplorationStatus.BUDGET_EXHAUSTED, NOTE_TOKENS)


def _tool_name(tool: BaseTool | dict[str, Any]) -> str | None:
    return tool.name if isinstance(tool, BaseTool) else tool.get("name")


def _response_messages(response: Any) -> list[BaseMessage]:
    if isinstance(response, ExtendedModelResponse):
        response = response.model_response
    if isinstance(response, ModelResponse):
        return list(response.result)
    if isinstance(response, AIMessage):
        return [response]
    return []


class ExplorationGuard(AgentMiddleware):
    """Shows the model only the permitted tools and counts every step.

    Placed innermost, so it sees the final tool list of any SDK middleware
    (for Deep Agents: todo, file system, shell and subagent tools) and removes
    everything that is not a permitted read-only document tool. A call to any
    other tool is refused before it runs.
    """

    def __init__(self, session: _Session) -> None:
        super().__init__()
        self._session = session

    def _narrow(self, request: ModelRequest) -> ModelRequest:
        self._session.step()
        tools = [t for t in request.tools if _tool_name(t) in self._session.tools]
        return request.override(tools=tools)

    def _call_name(self, request: Any) -> str:
        return str(request.tool_call.get("name", ""))

    def wrap_model_call(self, request, handler):
        response = handler(self._narrow(request))
        self._session.model_used(_response_messages(response))
        return response

    async def awrap_model_call(self, request, handler):
        response = await handler(self._narrow(request))
        self._session.model_used(_response_messages(response))
        return response

    def wrap_tool_call(self, request, handler):
        self._session.tool(self._call_name(request))
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        self._session.tool(self._call_name(request))
        return await handler(request)


def _document_tools(
    documents: Mapping[str, str], session: _Session
) -> tuple[BaseTool, ...]:
    """Read-only tools over this request's masked documents only."""

    def text_of(document_ref: str) -> str:
        if document_ref not in documents:
            raise session.halt(ExplorationStatus.FAILED, NOTE_SCOPE)
        return documents[document_ref]

    def list_documents() -> str:
        """List the references of the documents you may read."""
        return "\n".join(sorted(documents))

    def read_document(document_ref: str) -> str:
        """Return the full masked text of one allowed document."""
        return text_of(document_ref)

    def search_documents(query: str) -> str:
        """Return lines of the allowed documents that contain the query."""
        needle = query.strip().casefold()
        if not needle:
            return ""
        hits = [
            f"{ref}: {line.strip()}"
            for ref in sorted(documents)
            for line in documents[ref].splitlines()
            if needle in line.casefold()
        ]
        return "\n".join(hits[:_MAX_SEARCH_LINES])

    functions = {
        LIST_DOCUMENTS: list_documents,
        READ_DOCUMENT: read_document,
        SEARCH_DOCUMENTS: search_documents,
    }
    return tuple(
        StructuredTool.from_function(functions[name], name=name)
        for name in sorted(session.tools)
    )


def _request_data(request: EvidenceRequest) -> str:
    """Request fields handed to the agent as data, not instructions."""
    return json.dumps(
        {
            "criterion_id": request.criterion_id,
            "issue": request.issue,
            "allowed_documents": sorted(request.allowed_documents),
            "known_fact_ids": sorted(request.known_fact_ids),
        },
        ensure_ascii=False,
    )


@dataclass(frozen=True)
class DeepAgentEvidenceExplorer:
    """EvidenceExplorer backed by an agent built per request."""

    documents: MaskedDocumentSource
    prompts: PromptProvider
    prompt_name: str
    agent_factory: AgentFactory
    clock: Callable[[], float] = field(default=time.monotonic)

    async def explore(self, request: EvidenceRequest) -> EvidenceFindings:
        budget = request.budget
        session = _Session(budget=budget, tools=budget.allowed_tools)
        started = self.clock()

        def finish(
            status: ExplorationStatus,
            note: str = "",
            evidence: tuple[CandidateEvidence, ...] = (),
        ) -> EvidenceFindings:
            usage = ExplorationUsage(
                steps=session.steps,
                tokens=session.tokens,
                elapsed_seconds=max(self.clock() - started, 0.0),
            )
            return EvidenceFindings(
                status=status, evidence=evidence, note=note, usage=usage
            )

        if not budget.allowed_tools <= READ_ONLY_TOOLS:
            return finish(ExplorationStatus.FAILED, NOTE_DISABLED_TOOL)
        if not budget.allowed_tools:
            return finish(ExplorationStatus.FAILED, NOTE_NO_TOOLS)
        texts = self._load_documents(request)
        if texts is None:
            return finish(ExplorationStatus.FAILED, NOTE_DOCUMENT_UNAVAILABLE)

        try:
            async with asyncio.timeout(budget.timeout_seconds):
                proposal = await self._run(request, texts, session)
        except TimeoutError:
            return finish(ExplorationStatus.BUDGET_EXHAUSTED, NOTE_TIMEOUT)
        except _Stop as stop:
            return finish(stop.status, stop.note)
        except GraphRecursionError:
            return finish(ExplorationStatus.BUDGET_EXHAUSTED, NOTE_STEPS)
        except Exception:
            # The SDK may wrap or swallow our stop; the session keeps the reason.
            if session.stop is not None:
                return finish(session.stop.status, session.stop.note)
            return finish(ExplorationStatus.FAILED, NOTE_ERROR)
        if session.stop is not None:
            return finish(session.stop.status, session.stop.note)
        if proposal is None:
            return finish(ExplorationStatus.FAILED, NOTE_NO_ANSWER)
        if not proposal.evidence:
            return finish(ExplorationStatus.NOT_FOUND, NOTE_NOTHING)
        evidence = _verified(proposal, texts)
        if not evidence:
            return finish(ExplorationStatus.NOT_FOUND, NOTE_UNVERIFIED)
        return finish(ExplorationStatus.FOUND, evidence=evidence)

    def _load_documents(self, request: EvidenceRequest) -> dict[str, str] | None:
        texts: dict[str, str] = {}
        for ref in sorted(request.allowed_documents):
            document = self.documents.get(request.application_id, ref)
            if document is None or not document.masked:
                return None
            texts[ref] = document.text
        return texts

    async def _run(
        self, request: EvidenceRequest, texts: dict[str, str], session: _Session
    ) -> EvidenceProposal | None:
        try:
            prompt = await asyncio.to_thread(self.prompts.get, self.prompt_name)
            filled = prompt.render(
                criterion_id=request.criterion_id,
                issue=request.issue,
                allowed_documents=", ".join(sorted(request.allowed_documents)),
                known_fact_ids=", ".join(sorted(request.known_fact_ids)) or "-",
            )
        except Exception as error:
            raise _Stop(ExplorationStatus.FAILED, NOTE_PROMPT) from error

        data = {"role": "user", "content": _request_data(request)}
        if isinstance(filled, str):
            system_prompt, messages = filled, [data]
        else:
            system_prompt, messages = None, [*filled, data]

        agent = self.agent_factory(
            AgentSpec(
                tools=_document_tools(texts, session),
                system_prompt=system_prompt,
                middleware=(ExplorationGuard(session),),
                response_format=EvidenceProposal,
            )
        )
        # Backstop only: the guard stops at max_steps long before this.
        limit = 2 * request.budget.max_steps + 10
        result = await agent.ainvoke(
            {"messages": messages}, config={"recursion_limit": limit}
        )
        answer = result.get("structured_response")
        if answer is None:
            return None
        try:
            return EvidenceProposal.model_validate(answer, from_attributes=True)
        except ValidationError:
            return None


def _verified(
    proposal: EvidenceProposal, texts: Mapping[str, str]
) -> tuple[CandidateEvidence, ...]:
    """Keep proposals whose quote appears verbatim in an allowed document."""
    kept: list[CandidateEvidence] = []
    for item in proposal.evidence:
        text = texts.get(item.document_ref)
        if text is None or item.quote not in text:
            continue
        kept.append(
            CandidateEvidence(
                document_ref=item.document_ref, quote=item.quote, claim=item.claim
            )
        )
    return tuple(dict.fromkeys(kept))


__all__ = [
    "READ_ONLY_TOOLS",
    "AgentFactory",
    "AgentRunner",
    "AgentSpec",
    "DeepAgentEvidenceExplorer",
    "EvidenceProposal",
    "ExplorationGuard",
    "MaskedDocumentSource",
    "ProposedEvidence",
]
