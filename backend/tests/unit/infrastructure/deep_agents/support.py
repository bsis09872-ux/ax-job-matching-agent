"""Synthetic documents, prompts and a scripted chat model for explorer tests."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from job_matching.application.deep_agent import EvidenceRequest, ExplorationBudget
from job_matching.application.ports import Prompt
from job_matching.domain.state import Document
from job_matching.infrastructure.deep_agents.explorer import READ_ONLY_TOOLS

APP = "app-synthetic-1"
OTHER_APP = "app-synthetic-2"
RESUME = "resume"
PORTFOLIO = "portfolio"
RESUME_TEXT = "경력\n가상회사에서 데이터 파이프라인을 2년간 운영했다.\n자격 없음"
PORTFOLIO_TEXT = "프로젝트\n가상 추천 시스템의 배치 작업을 설계했다."
OTHER_TEXT = "다른 지원자의 비공개 경력 문장"


class FakeDocuments:
    def __init__(self, masked: bool = True) -> None:
        self.calls: list[tuple[str, str]] = []
        self._docs = {
            (APP, RESUME): Document(kind="이력서", text=RESUME_TEXT, masked=masked),
            (APP, PORTFOLIO): Document(
                kind="포트폴리오", text=PORTFOLIO_TEXT, masked=masked
            ),
            (OTHER_APP, RESUME): Document(kind="이력서", text=OTHER_TEXT, masked=True),
        }

    def get(self, application_id: str, document_ref: str) -> Document | None:
        self.calls.append((application_id, document_ref))
        return self._docs.get((application_id, document_ref))


class FakePrompts:
    def __init__(self, template: Any = "SYNTHETIC {{criterion_id}} {{issue}}") -> None:
        self.template = template
        self.names: list[str] = []

    def get(self, name: str) -> Prompt:
        self.names.append(name)
        if isinstance(self.template, Exception):
            raise self.template
        return Prompt(name=name, version=1, template=self.template)


def budget(**overrides: Any) -> ExplorationBudget:
    values: dict[str, Any] = {
        "max_steps": 10,
        "timeout_seconds": 5.0,
        "max_tokens": 1_000,
        "allowed_tools": READ_ONLY_TOOLS,
    }
    values.update(overrides)
    return ExplorationBudget(**values)


def request(**overrides: Any) -> EvidenceRequest:
    values: dict[str, Any] = {
        "application_id": APP,
        "criterion_id": "C1",
        "issue": "합성 쟁점",
        "allowed_documents": frozenset({RESUME, PORTFOLIO}),
        "budget": budget(),
    }
    values.update(overrides)
    return EvidenceRequest(**values)


def ai(
    *calls: tuple[str, dict[str, Any]], tokens: int | None = 10, text: str = ""
) -> AIMessage:
    usage = (
        None
        if tokens is None
        else {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    )
    return AIMessage(
        content=text,
        tool_calls=[
            {"name": name, "args": args, "id": f"call-{i}"}
            for i, (name, args) in enumerate(calls)
        ],
        usage_metadata=usage,
    )


def answer(*items: dict[str, str], tokens: int | None = 10) -> AIMessage:
    return ai(("EvidenceProposal", {"evidence": list(items)}), tokens=tokens)


def _name(tool: Any) -> str:
    if isinstance(tool, dict):
        return tool.get("name") or tool["function"]["name"]
    return tool.name


class ScriptedModel(BaseChatModel):
    """Replies in order and records the tool names bound at each call."""

    replies: list[AIMessage]
    bound: list[list[str]] = Field(default_factory=list)
    seen: list[list[Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **_: Any) -> "ScriptedModel":
        self.bound.append(sorted(_name(t) for t in tools))
        return self

    def _generate(self, messages, stop=None, run_manager=None, **_):
        self.seen.append(list(messages))
        if not self.replies:
            raise RuntimeError("script exhausted")
        return ChatResult(generations=[ChatGeneration(message=self.replies.pop(0))])
