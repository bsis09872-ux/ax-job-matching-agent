"""DeepAgentEvidenceExplorer: scope, budget, tool allow-list, failures, contract.

Two kinds of agents, both offline:
- a fake agent behind the factory seam (drives tools directly)
- LangChain ``create_agent`` (a core dependency) with a scripted chat model,
  which runs the real ``ExplorationGuard`` middleware the SDK factory also uses.
"""

import asyncio
import json

import deep_agent_support as s
import pytest
from langchain.agents import create_agent

from job_matching.application.deep_agent import (
    EvidenceFindings,
    ExplorationStatus,
    usable_evidence,
)
from job_matching.infrastructure.deep_agents import explorer as ex
from job_matching.infrastructure.deep_agents.explorer import (
    AgentSpec,
    DeepAgentEvidenceExplorer,
    EvidenceProposal,
)

pytestmark = pytest.mark.asyncio

GOOD = {
    "document_ref": s.RESUME,
    "quote": "가상회사에서 데이터 파이프라인을 2년간 운영했다.",
    "claim": "데이터 파이프라인 운영 경험 2년",
}


class FakeAgent:
    """Calls the given tools by name, then returns a scripted answer."""

    def __init__(self, spec, calls=(), answer=None, error=None, delay=0.0):
        self.spec = spec
        self.calls = calls
        self.answer = answer
        self.error = error
        self.delay = delay
        self.inputs = []

    async def ainvoke(self, input, config=None):
        self.inputs.append((input, config))
        tools = {t.name: t for t in self.spec.tools}
        for name, args in self.calls:
            guard = self.spec.middleware[0]
            guard._session.tool(name)
            tools[name].invoke(args)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return {"structured_response": self.answer}


def fake_factory(built, **behaviour):
    def build(spec: AgentSpec):
        agent = FakeAgent(spec, **behaviour)
        built.append(agent)
        return agent

    return build


def explorer(documents, prompts, factory):
    return DeepAgentEvidenceExplorer(
        documents=documents,
        prompts=prompts,
        prompt_name="synthetic-explorer",
        agent_factory=factory,
    )


def scripted(model):
    def build(spec: AgentSpec):
        return create_agent(
            model,
            tools=list(spec.tools),
            system_prompt=spec.system_prompt,
            middleware=list(spec.middleware),
            response_format=spec.response_format,
        )

    return build


async def run(documents, prompts, factory, request=None) -> EvidenceFindings:
    return await explorer(documents, prompts, factory).explore(request or s.request())


# ── contract shape and verification ─────────────────────
async def test_found_evidence_is_verbatim_and_usable(documents, prompts):
    built = []
    proposal = EvidenceProposal.model_validate({"evidence": [GOOD]})
    req = s.request()
    findings = await run(
        documents,
        prompts,
        fake_factory(
            built,
            calls=[("read_document", {"document_ref": s.RESUME})],
            answer=proposal,
        ),
        req,
    )
    assert findings.status is ExplorationStatus.FOUND
    assert [e.model_dump() for e in findings.evidence] == [GOOD]
    assert findings.note == ""
    assert findings.usage.steps == 1
    assert usable_evidence(req, findings) == findings.evidence
    assert set(EvidenceFindings.model_fields) == {"status", "evidence", "note", "usage"}


async def test_request_data_and_prompt_reach_the_agent(documents, prompts):
    built = []
    await run(documents, prompts, fake_factory(built, answer=EvidenceProposal()))
    spec = built[0].spec
    assert prompts.names == ["synthetic-explorer"]
    assert spec.system_prompt == "SYNTHETIC C1 합성 쟁점"
    assert spec.response_format is EvidenceProposal
    ((input, config),) = built[0].inputs
    data = json.loads(input["messages"][-1]["content"])
    assert data == {
        "criterion_id": "C1",
        "issue": "합성 쟁점",
        "allowed_documents": [s.PORTFOLIO, s.RESUME],
        "known_fact_ids": [],
    }
    assert config["recursion_limit"] > 0


async def test_chat_prompt_messages_come_before_the_data(documents):
    prompts = s.FakePrompts([{"role": "system", "content": "SYNTHETIC {{issue}}"}])
    built = []
    await run(documents, prompts, fake_factory(built, answer=EvidenceProposal()))
    messages = built[0].inputs[0][0]["messages"]
    assert built[0].spec.system_prompt is None
    assert messages[0] == {"role": "system", "content": "SYNTHETIC 합성 쟁점"}
    assert messages[-1]["role"] == "user"


async def test_paraphrased_quote_is_dropped(documents, prompts):
    bad = {**GOOD, "quote": "데이터 파이프라인을 오래 운영했다"}
    findings = await run(
        documents,
        prompts,
        fake_factory([], answer=EvidenceProposal.model_validate({"evidence": [bad]})),
    )
    assert findings.status is ExplorationStatus.NOT_FOUND
    assert findings.evidence == ()
    assert findings.note == ex.NOTE_UNVERIFIED


async def test_quote_from_a_document_outside_the_request_is_dropped(documents, prompts):
    outside = {**GOOD, "document_ref": "other", "quote": s.OTHER_TEXT}
    proposal = EvidenceProposal.model_validate({"evidence": [outside, GOOD]})
    findings = await run(documents, prompts, fake_factory([], answer=proposal))
    assert [e.document_ref for e in findings.evidence] == [s.RESUME]


async def test_empty_proposal_is_not_found(documents, prompts):
    findings = await run(
        documents, prompts, fake_factory([], answer=EvidenceProposal())
    )
    assert findings.status is ExplorationStatus.NOT_FOUND
    assert findings.note == ex.NOTE_NOTHING


async def test_missing_answer_is_failed(documents, prompts):
    findings = await run(documents, prompts, fake_factory([], answer=None))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_NO_ANSWER


async def test_proposal_has_no_grade_or_score_field():
    with pytest.raises(ValueError):
        EvidenceProposal.model_validate({"evidence": [{**GOOD, "grade": 4}]})
    with pytest.raises(ValueError):
        EvidenceProposal.model_validate({"evidence": [], "score": 1.0})


# ── scope ───────────────────────────────────────────────
async def test_only_this_applicants_allowed_documents_are_loaded(documents, prompts):
    req = s.request(allowed_documents=frozenset({s.RESUME}))
    built = []
    await run(documents, prompts, fake_factory(built, answer=EvidenceProposal()), req)
    assert documents.calls == [(s.APP, s.RESUME)]
    listed = {t.name: t for t in built[0].spec.tools}["list_documents"].invoke({})
    assert listed == s.RESUME


async def test_reading_a_document_outside_the_request_fails(documents, prompts):
    req = s.request(allowed_documents=frozenset({s.RESUME}))
    findings = await run(
        documents,
        prompts,
        fake_factory(
            [],
            calls=[("read_document", {"document_ref": s.PORTFOLIO})],
            answer=EvidenceProposal.model_validate({"evidence": [GOOD]}),
        ),
        req,
    )
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_SCOPE
    assert findings.evidence == ()


@pytest.mark.parametrize(
    "ref", ["../other", "/etc/passwd", "C:/secrets/x", s.OTHER_APP]
)
async def test_path_like_references_are_refused(documents, prompts, ref):
    findings = await run(
        documents,
        prompts,
        fake_factory([], calls=[("read_document", {"document_ref": ref})]),
    )
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_SCOPE


async def test_search_reads_only_allowed_documents(documents, prompts):
    built = []
    await run(documents, prompts, fake_factory(built, answer=EvidenceProposal()))
    search = {t.name: t for t in built[0].spec.tools}["search_documents"]
    assert search.invoke({"query": "파이프라인"}) == (
        f"{s.RESUME}: 가상회사에서 데이터 파이프라인을 2년간 운영했다."
    )
    assert search.invoke({"query": "비공개"}) == ""
    assert search.invoke({"query": "  "}) == ""


async def test_missing_document_fails_before_the_agent_runs(documents, prompts):
    built = []
    req = s.request(allowed_documents=frozenset({"unknown"}))
    findings = await run(documents, prompts, fake_factory(built), req)
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_DOCUMENT_UNAVAILABLE
    assert built == []


async def test_unmasked_document_fails_before_the_agent_runs(prompts):
    built = []
    findings = await run(s.FakeDocuments(masked=False), prompts, fake_factory(built))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_DOCUMENT_UNAVAILABLE
    assert built == []


# ── tool allow-list ─────────────────────────────────────
@pytest.mark.parametrize(
    "tool", ["write_file", "edit_file", "execute", "task", "ls", "read_file", "http"]
)
async def test_budget_listing_a_non_document_tool_fails(documents, prompts, tool):
    built = []
    req = s.request(budget=s.budget(allowed_tools=frozenset({"read_document", tool})))
    findings = await run(documents, prompts, fake_factory(built), req)
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_DISABLED_TOOL
    assert built == []


async def test_budget_with_no_tools_fails(documents, prompts):
    req = s.request(budget=s.budget(allowed_tools=frozenset()))
    findings = await run(documents, prompts, fake_factory([]), req)
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_NO_TOOLS


async def test_only_allowed_tools_are_built(documents, prompts):
    built = []
    req = s.request(budget=s.budget(allowed_tools=frozenset({"read_document"})))
    await run(documents, prompts, fake_factory(built, answer=EvidenceProposal()), req)
    assert [t.name for t in built[0].spec.tools] == ["read_document"]


async def test_calling_a_tool_outside_the_budget_fails(documents, prompts):
    req = s.request(budget=s.budget(allowed_tools=frozenset({"read_document"})))
    model = s.ScriptedModel(
        replies=[s.ai(("search_documents", {"query": "x"})), s.answer(GOOD)]
    )
    findings = await run(documents, prompts, scripted(model), req)
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_SCOPE
    assert model.bound[0] == ["EvidenceProposal", "read_document"]


# ── budget: steps, tokens, timeout ──────────────────────
async def test_full_run_through_the_guard(documents, prompts):
    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME}), tokens=30),
            s.answer(GOOD, tokens=20),
        ]
    )
    findings = await run(documents, prompts, scripted(model))
    assert findings.status is ExplorationStatus.FOUND
    assert findings.usage.steps == 3  # model, tool, model
    assert findings.usage.tokens == 50
    assert s.RESUME_TEXT in model.seen[1][-1].content


async def test_step_limit_ends_in_budget_exhausted(documents, prompts):
    req = s.request(budget=s.budget(max_steps=2))
    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME})),
            s.answer(GOOD),
        ]
    )
    findings = await run(documents, prompts, scripted(model), req)
    assert findings.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert findings.note == ex.NOTE_STEPS
    assert findings.evidence == ()
    assert findings.usage.steps == 2


async def test_looping_agent_stops_at_the_step_limit(documents, prompts):
    req = s.request(budget=s.budget(max_steps=5))
    loop = [s.ai(("list_documents", {})) for _ in range(20)]
    findings = await run(
        documents, prompts, scripted(s.ScriptedModel(replies=loop)), req
    )
    assert findings.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert findings.usage.steps == 5


async def test_token_limit_ends_in_budget_exhausted(documents, prompts):
    req = s.request(budget=s.budget(max_tokens=100))
    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME}), tokens=60),
            s.answer(GOOD, tokens=60),
        ]
    )
    findings = await run(documents, prompts, scripted(model), req)
    assert findings.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert findings.note == ex.NOTE_TOKENS
    assert findings.evidence == ()
    assert findings.usage.tokens == 120


async def test_missing_token_usage_fails_closed(documents, prompts):
    model = s.ScriptedModel(replies=[s.answer(GOOD, tokens=None)])
    findings = await run(documents, prompts, scripted(model))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_NO_USAGE


async def test_timeout_ends_in_budget_exhausted(documents, prompts):
    req = s.request(budget=s.budget(timeout_seconds=0.05))
    findings = await run(
        documents, prompts, fake_factory([], answer=EvidenceProposal(), delay=5), req
    )
    assert findings.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert findings.note == ex.NOTE_TIMEOUT
    assert findings.usage.elapsed_seconds < 5


# ── failures: fixed notes, no document text ─────────────
async def test_model_error_is_failed_without_details(documents, prompts):
    error = RuntimeError(f"provider said: {s.RESUME_TEXT} key=sk-synthetic")
    findings = await run(documents, prompts, fake_factory([], error=error))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_ERROR


async def test_scripted_model_error_is_failed(documents, prompts):
    findings = await run(documents, prompts, scripted(s.ScriptedModel(replies=[])))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_ERROR


async def test_prompt_error_is_failed(documents):
    prompts = s.FakePrompts(RuntimeError("langfuse down"))
    built = []
    findings = await run(documents, prompts, fake_factory(built))
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_PROMPT
    assert built == []


async def test_notes_carry_no_document_text():
    notes = [v for k, v in vars(ex).items() if k.startswith("NOTE_")]
    assert notes
    for note in notes:
        assert s.RESUME_TEXT not in note and "{" not in note


async def test_cancellation_is_not_swallowed(documents, prompts):
    task = asyncio.create_task(
        run(documents, prompts, fake_factory([], answer=EvidenceProposal(), delay=5))
    )
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
