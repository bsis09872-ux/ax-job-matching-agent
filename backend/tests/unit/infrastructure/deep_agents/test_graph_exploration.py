"""Deep Agent exploration connected to the real evaluation graph, offline.

The explorer is the real DeepAgentEvidenceExplorer, built by wiring, over
LangChain ``create_agent`` with a scripted chat model (no extra needed); the
SDK variant is skipped without the ``deep-agents`` extra. Documents, the
extractor, evaluators, reviewer and policy are the graph tests' synthetic
fakes. Every number here is a synthetic test value, not policy.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import deep_agent_support as d
import graph_support as s
import pytest
from langchain.agents import create_agent
from langchain_core.callbacks import BaseCallbackHandler
from langfuse._client.resource_manager import LangfuseResourceManager
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from job_matching import wiring
from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    ExplorationStatus,
    ExplorationUsage,
)
from job_matching.application.evidence_exploration import (
    NOTE_UNVERIFIED,
    ExplorationSettings,
    LedgerDocuments,
)
from job_matching.application.graph.applicant import build_applicant_graph
from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.graph.consensus import build_consensus_graph
from job_matching.application.graph.exploration import FactLabel, GraphExploration
from job_matching.application.tracing import TraceRun
from job_matching.application.use_cases.batch import (
    batch_thread_id,
    resume_batch,
    start_batch,
)
from job_matching.infrastructure.langfuse.client import (
    langfuse_run_tracer,
    private_langfuse_client,
)
from job_matching.shared.config import PromptNames

pytestmark = pytest.mark.asyncio

RESUME = "이력서"  # LedgerDocuments: the document kind is the reference
# A line of A's resume the fake extractor ignores: only exploration can find it.
EXTRA = "탐색으로만 찾을 수 있는 가상 성과 문장이다"
# A line only B's resume has.
B_ONLY = "다른 합성 지원자만 쓴 가상 경력 문장이다"
FABRICATED = "어느 서류에도 없는 지어낸 문장이다"
# The fake evaluators read a grade hint from a fact's claim.
CLAIM = "C2 3 탐색 근거"
CONFLICT_C2 = "이의 C2 사실 2 x"  # HR Agent challenges C2 (owner: Tech Lead)
CONFLICT_C5 = "이의 C5 사실 2 y"  # Tech Lead challenges C5 (owner: HR Agent)


def settings(**overrides: Any) -> ExplorationSettings:
    values: dict[str, Any] = {
        "eligible_criteria": frozenset({"C2", "C5"}),
        "triggers": frozenset({"사실 충돌"}),
        "max_linked_facts": 5,
        "max_calls_per_applicant": 1,
        "max_calls_per_batch": 10,
        "max_batch_tokens": 10_000,
        "call_timeout_seconds": 5.0,
        "budget": d.budget(),
    }
    values.update(overrides)
    return ExplorationSettings(**values)


def classify(case, evidence: CandidateEvidence) -> FactLabel:
    return FactLabel(kind="성과", links=(case.criterion_id,))


def found(*quotes: str) -> list:
    """One exploration: read the resume, then propose the quotes."""
    return [
        d.ai(("read_document", {"document_ref": RESUME})),
        d.answer(
            *({"document_ref": RESUME, "quote": q, "claim": CLAIM} for q in quotes)
        ),
    ]


class Agents:
    """Agent factory: a fresh scripted model per exploration, kept for checks."""

    def __init__(self, *quotes: str) -> None:
        self.quotes = quotes or (EXTRA,)
        self.models: list[d.ScriptedModel] = []

    def __call__(self, spec):
        model = d.ScriptedModel(replies=found(*self.quotes))
        self.models.append(model)
        return create_agent(
            model,
            tools=list(spec.tools),
            system_prompt=spec.system_prompt,
            middleware=list(spec.middleware),
            response_format=spec.response_format,
        )

    def seen(self, i: int) -> str:
        return "\n".join(str(m.content) for m in self.models[i].seen[-1])


class Spy:
    """Wraps explorer_for and keeps the documents each explorer was built over."""

    def __init__(self, explorer_for) -> None:
        self.explorer_for = explorer_for
        self.documents: list[LedgerDocuments] = []

    def __call__(self, documents):
        self.documents.append(documents)
        return self.explorer_for(documents)


@dataclass(frozen=True)
class Logged(GraphExploration):
    """Keeps every record it returns (batch output holds no applicant State)."""

    log: list = field(default_factory=list, compare=False)

    async def explore(self, *args):
        ledger, reviews, records = await super().explore(*args)
        self.log.extend(records)
        return ledger, reviews, records

    def by_app(self) -> dict:
        return {r.application_id: r for r in self.log}


def exploration(agents=None, **overrides: Any) -> tuple[Logged, Spy]:
    built = wiring.build_graph_exploration(
        names=PromptNames(explorer="synthetic-explorer"),
        prompts=d.FakePrompts(),
        model=None,
        exploration_settings=settings(**overrides),
        classify=classify,
        agent_factory=agents if agents is not None else Agents(),
    )
    spy = Spy(built.explorer_for)
    return Logged(built.settings, spy, built.classify), spy


def world(*a_lines: str, b_lines: tuple[str, ...] | None = None) -> s.World:
    w = s.World()
    w.documents.files["A-resume"] = s.document(*s.STRONG, *a_lines)
    if b_lines is not None:
        w.documents.files["B-resume"] = s.document(*s.STRONG, *b_lines)
    return w


def deps(w: s.World, exp: GraphExploration | None):
    from dataclasses import replace

    return replace(w.deps(), exploration=exp)


async def run_applicant(w: s.World, exp: GraphExploration | None, config=None):
    b = s.bundle()
    graph = build_applicant_graph(deps(w, exp), s.SETTINGS)
    return await graph.ainvoke(
        {
            "application": s.application("A"),
            "posting": b.posting,
            "policy": b.evaluation,
        },
        config,
    )


def thread(batch_id: str) -> str:
    return batch_thread_id(s.bundle().posting.id, batch_id)


async def start(w, exp, apps="A", *, saver=None, batch_id="b1", tracer=None):
    graph = build_batch_graph(
        deps(w, exp), s.SETTINGS, checkpointer=saver or s.memory_saver()
    )
    kwargs = {"tracer": tracer} if tracer else {}
    return await start_batch(
        graph,
        s.bundle(),
        batch_id,
        [s.application(i) for i in apps],
        max_concurrency=1,
        **kwargs,
    )


# ── disabled ────────────────────────────────────────────


async def test_disabled_builds_the_same_graph_and_results():
    nodes = set(build_consensus_graph(s.World().deps(), s.SETTINGS).get_graph().nodes)
    assert nodes == {
        "__start__",
        "tech_lead",
        "hr_agent",
        "detect",
        "review",
        "aggregate",
        "__end__",
    }
    saver = s.memory_saver()
    plain = await run_applicant(world(CONFLICT_C2, EXTRA), None)
    batch = await start(world(CONFLICT_C2, EXTRA), None, saver=saver)
    # Nothing of exploration in State or checkpoints.
    assert "explorations" not in plain and "conflict_reviews" not in plain
    assert "explorations" not in batch
    stored = s.stored_bytes(saver)
    assert b"explorations" not in stored and b"conflict_reviews" not in stored

    # Connected, but the conditions never hold: the result is the same.
    agents = Agents()
    exp, _ = exploration(agents, triggers=frozenset({"해석 충돌"}))
    out = await run_applicant(world(CONFLICT_C2, EXTRA), exp)
    assert out["result"] == plain["result"]
    assert agents.models == []
    assert [(r.decision, r.calls) for r in out["explorations"]] == [
        ("trigger_not_allowed", 0)
    ]


async def test_no_conflict_means_no_exploration():
    agents = Agents()
    exp, spy = exploration(agents)
    out = await run_applicant(world(EXTRA), exp)
    assert agents.models == [] and spy.documents == []
    assert out.get("explorations", []) == []


async def test_a_failed_review_stays_a_system_issue_without_exploration():
    async def down(disagreement, ledger):
        raise TimeoutError("llm timeout")

    agents = Agents()
    exp, _ = exploration(agents)
    w = world(CONFLICT_C2, EXTRA)
    w.reviewer.review = down
    out = await run_applicant(w, exp)
    assert agents.models == []
    assert not out["result"].rankable
    assert [i.stage for i in out["result"].issues] == ["평가 출력"]


# ── enabled ─────────────────────────────────────────────


async def test_verified_evidence_becomes_a_new_fact_before_the_owner_re_grades():
    plain = await run_applicant(world(CONFLICT_C2, EXTRA), None)
    agents = Agents()
    w = world(CONFLICT_C2, EXTRA)
    exp, _ = exploration(agents)
    out = await run_applicant(w, exp)

    assert len(agents.models) == 1  # called once
    before = plain["result"].facts
    facts = out["result"].facts
    assert facts[: len(before)] == before  # existing IDs and facts unchanged
    (new,) = facts[len(before) :]
    assert new.id == f"F{len(before) + 1}"
    assert (new.source, new.kind, new.quote, new.claim, new.links) == (
        RESUME,
        "성과",
        EXTRA,
        CLAIM,
        ["C2"],
    )
    (record,) = out["explorations"]
    assert (record.criterion_id, record.round, record.decision, record.status) == (
        "C2",
        1,
        "explore",
        "found",
    )
    assert (record.calls, record.tokens, record.added_fact_ids) == (1, 20, [new.id])

    # The owner re-grades with the new fact in the ledger and the review note.
    regrade = w.tech.requests[-1]
    assert regrade.focus == ["C2"]
    assert new.id in [f.id for f in regrade.ledger.facts]
    assert new.id in regrade.reviews[0].evidence_ids
    assert w.reviewer.calls == 1 and w.hr.calls == 1
    assert new.id in out["result"].criteria["C2"].evidence_ids
    # Grades come from the evaluators only: same as without exploration here.
    assert out["result"].criteria["C2"].grade == plain["result"].criteria["C2"].grade


async def test_fabricated_and_foreign_quotes_never_reach_the_ledger():
    agents = Agents(FABRICATED, B_ONLY)
    exp, _ = exploration(agents)
    out = await run_applicant(world(CONFLICT_C2, EXTRA), exp)
    assert len(agents.models) == 1
    (record,) = out["explorations"]
    assert (record.status, record.added_fact_ids, record.calls) == ("not_found", [], 1)
    quotes = {f.quote for f in out["result"].facts}
    assert FABRICATED not in quotes and B_ONLY not in quotes


class LyingExplorer:
    """A port implementation that skips its own checks."""

    def __init__(self, items) -> None:
        self.items = items

    async def explore(self, request) -> EvidenceFindings:
        return EvidenceFindings(
            status=ExplorationStatus.FOUND,
            evidence=tuple(CandidateEvidence(**i) for i in self.items),
            usage=ExplorationUsage(steps=1, tokens=5),
        )


async def test_graph_re_verifies_whatever_the_port_returns():
    items = [
        {"document_ref": RESUME, "quote": FABRICATED, "claim": CLAIM},
        {"document_ref": RESUME, "quote": B_ONLY, "claim": CLAIM},
        {"document_ref": "포트폴리오", "quote": EXTRA, "claim": CLAIM},
    ]
    exp = GraphExploration(settings(), lambda docs: LyingExplorer(items), classify)
    out = await run_applicant(world(CONFLICT_C2, EXTRA), exp)
    (record,) = out["explorations"]
    assert (record.status, record.rejected, record.note) == (
        "not_found",
        3,
        NOTE_UNVERIFIED,
    )
    assert record.added_fact_ids == []
    assert {f.quote for f in out["result"].facts}.isdisjoint(
        {FABRICATED, B_ONLY, EXTRA}
    )


async def test_explorer_reads_only_this_applicants_masked_documents():
    agents = Agents()  # always proposes A's EXTRA line
    exp, spy = exploration(agents)
    await start(world(CONFLICT_C2, EXTRA, b_lines=(CONFLICT_C2, B_ONLY)), exp, "AB")
    by_app = exp.by_app()
    assert by_app["A"].added_fact_ids and not by_app["B"].added_fact_ids
    assert by_app["B"].status == "not_found"  # A's text is not in B's documents

    assert sorted(docs.application_id for docs in spy.documents) == ["A", "B"]
    for docs in spy.documents:
        other = "B" if docs.application_id == "A" else "A"
        assert docs.get(other, RESUME) is None
        text = docs.get(docs.application_id, RESUME).text
        assert docs.get(docs.application_id, RESUME).masked
        assert s.PHONE not in text
        assert (B_ONLY in text) == (docs.application_id == "B")
    for i in range(len(agents.models)):
        seen = agents.seen(i)
        assert s.PHONE not in seen
        assert not (EXTRA in seen and B_ONLY in seen)


# ── limits and budget ───────────────────────────────────


async def test_applicant_limit_stops_the_second_call():
    agents = Agents()
    exp, _ = exploration(agents, max_calls_per_applicant=1)
    out = await run_applicant(world(CONFLICT_C2, CONFLICT_C5, EXTRA), exp)
    assert len(agents.models) == 1
    assert sorted(
        (r.criterion_id, r.decision, r.calls) for r in out["explorations"]
    ) == [
        ("C2", "explore", 1),
        ("C5", "applicant_limit", 0),
    ]


@pytest.mark.parametrize(
    ("overrides", "decision"),
    [
        ({"max_calls_per_batch": 1}, "batch_limit"),
        # Each call reserves the whole per-call budget before it starts.
        ({"max_batch_tokens": 1_000}, "token_budget"),
    ],
)
async def test_batch_limits_stop_later_applicants(overrides, decision):
    agents = Agents()
    exp, _ = exploration(agents, **overrides)
    out = await start(world(CONFLICT_C2, EXTRA, b_lines=(CONFLICT_C2,)), exp, "AB")
    assert len(agents.models) == 1
    assert sorted(r.decision for r in exp.log) == sorted(["explore", decision])
    assert "explorations" not in out  # applicant records stay in applicant State


# ── checkpoint resume ───────────────────────────────────

# A queued sibling task is dropped when the crash aborts the step (LangGraph internals).
_CRASH = pytest.mark.filterwarnings(
    "ignore:coroutine 'arun_with_retry' was never awaited"
)


@_CRASH
async def test_resume_after_a_crash_in_the_re_grade_does_not_explore_again():
    w = world(CONFLICT_C2, EXTRA)
    original = w.tech.evaluate
    calls = {"n": 0}

    async def crash_on_regrade(request):
        calls["n"] += 1
        if calls["n"] == 2:
            raise s.Crash
        return await original(request)

    w.tech.evaluate = crash_on_regrade
    saver = s.memory_saver()
    first = Agents()
    exp, _ = exploration(first)
    with pytest.raises(s.Crash):
        await start(w, exp, saver=saver)
    assert len(first.models) == 1

    # A new process: a new exploration object with an empty in-memory quota.
    w.tech.evaluate = original
    again = Agents()
    exp2, _ = exploration(again)
    graph = build_batch_graph(deps(w, exp2), s.SETTINGS, checkpointer=saver)
    out = await resume_batch(graph, s.bundle(), "b1")
    assert again.models == [] and exp2.log == []  # not explored again
    (record,) = exp.log
    assert record.calls == 1
    (result,) = out["results"]
    assert [f.quote for f in result.facts].count(EXTRA) == 1
    assert record.added_fact_ids[0] in result.criteria["C2"].evidence_ids
    quota = await exp2.quota(thread("b1"))
    assert (quota.batch_calls, quota.applicant_calls) == (1, {"A": 1})
    assert quota.batch_tokens == record.tokens


@_CRASH
async def test_resumed_batch_keeps_counting_the_batch_limit():
    w = world(CONFLICT_C2, EXTRA, b_lines=(CONFLICT_C2,))
    w.documents.crash = {"B-resume"}  # A explores and finishes, then B crashes
    saver = s.memory_saver()
    first = Agents()
    exp, _ = exploration(first, max_calls_per_batch=1)
    with pytest.raises(s.Crash):
        await start(w, exp, "AB", saver=saver)
    assert len(first.models) == 1

    w.documents.crash = set()
    again = Agents()
    exp2, _ = exploration(again, max_calls_per_batch=1)  # fresh in-memory quota
    graph = build_batch_graph(deps(w, exp2), s.SETTINGS, checkpointer=saver)
    out = await resume_batch(graph, s.bundle(), "b1")
    assert again.models == []  # A's call still counts after the resume
    assert exp.by_app()["A"].calls == 1
    assert [(r.application_id, r.decision) for r in exp2.log] == [("B", "batch_limit")]
    assert len(out["results"]) == 2


# ── tracing ─────────────────────────────────────────────


class ChatEvents(BaseCallbackHandler):
    def __init__(self) -> None:
        self.metadata: list[dict] = []

    def on_chat_model_start(self, serialized, messages, *, metadata=None, **kwargs):
        self.metadata.append(dict(metadata or {}))


class RecordingTracer:
    def __init__(self) -> None:
        self.handler = ChatEvents()

    def run_config(self, run: TraceRun) -> Mapping[str, Any]:
        return {"callbacks": [self.handler], "metadata": {"batch_id": run.batch_id}}

    def flush(self) -> None:
        return None


async def test_the_tracer_callbacks_reach_the_explorer():
    tracer = RecordingTracer()
    agents = Agents()
    exp, _ = exploration(agents)
    await start(world(CONFLICT_C2, EXTRA), exp, batch_id="t1", tracer=tracer)
    # The fake evaluators are not chat models: every chat event is the explorer's.
    assert len(tracer.handler.metadata) == 2  # read the document, then answer
    for meta in tracer.handler.metadata:
        assert meta["batch_id"] == "t1"
        assert meta["langgraph_node"] == "model"


@pytest.fixture
def exporter(monkeypatch):
    LangfuseResourceManager.reset()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://langfuse.invalid")
    monkeypatch.setenv("LANGFUSE_MEDIA_UPLOAD_ENABLED", "false")
    monkeypatch.delenv("LANGFUSE_TRACING_ENABLED", raising=False)
    memory = InMemorySpanExporter()
    yield memory
    LangfuseResourceManager.reset()


async def test_exploration_trace_carries_no_applicant_content(exporter):
    client = private_langfuse_client(
        tracing=True, tracer_provider=TracerProvider(), span_exporter=exporter
    )
    exp, _ = exploration()
    await start(world(CONFLICT_C2, EXTRA), exp, tracer=langfuse_run_tracer(client))
    assert exp.log[0].added_fact_ids

    spans = exporter.get_finished_spans()
    assert {"explore", "model"} <= {span.name for span in spans}
    sent = "\n".join(
        [span.name for span in spans]
        + [f"{k}={v}" for span in spans for k, v in span.attributes.items()]
        + [str(span.status.description) for span in spans]
    )
    for secret in (s.application("A").name, s.PHONE, EXTRA, CLAIM, "합성 쟁점"):
        assert secret not in sent
    assert not any(
        k.endswith((".input", ".output")) for span in spans for k in span.attributes
    )


# ── Deep Agents SDK (optional extra) ────────────────────


async def test_sdk_agent_in_the_graph():
    pytest.importorskip("deepagents")
    exp = wiring.build_graph_exploration(
        names=PromptNames(explorer="synthetic-explorer"),
        prompts=d.FakePrompts(),
        model=d.ScriptedModel(replies=found(EXTRA)),  # the SDK factory path
        exploration_settings=settings(),
        classify=classify,
    )
    out = await run_applicant(world(CONFLICT_C2, EXTRA), exp)
    (record,) = out["explorations"]
    assert (record.status, record.calls) == ("found", 1)
    assert EXTRA in {f.quote for f in out["result"].facts}
