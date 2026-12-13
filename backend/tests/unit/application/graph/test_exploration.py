"""graph/exploration.py on its own: new facts, records, quota seeding, checks.

Fake explorers stand in for the port; every number is a synthetic test value.
"""

import graph_support as s
import pytest
from pydantic import ValidationError

from job_matching.application.contracts import ConflictReview
from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    ExplorationBudget,
    ExplorationStatus,
    ExplorationUsage,
)
from job_matching.application.evidence_exploration import (
    ExplorationSettings,
    LedgerDocuments,
)
from job_matching.application.graph.exploration import (
    NOTE_LEDGER_REJECTED,
    ExplorationRecord,
    FactLabel,
    GraphExploration,
    add_explored_facts,
    next_fact_number,
    seeded_quota,
)
from job_matching.domain.state import Disagreement, Fact

LINE = "합성 근거 문장 하나"
SETTINGS = ExplorationSettings(
    eligible_criteria=frozenset({"C2"}),
    triggers=frozenset({"사실 충돌"}),
    max_linked_facts=3,
    max_calls_per_applicant=2,
    max_calls_per_batch=5,
    max_batch_tokens=500,
    call_timeout_seconds=5.0,
    budget=ExplorationBudget(
        max_steps=4,
        timeout_seconds=5.0,
        max_tokens=100,
        allowed_tools=frozenset({"read_document"}),
    ),
)


def fact(fid: str, quote: str = "C1 4 a") -> Fact:
    return Fact(id=fid, kind="프로젝트", claim=quote, quote=quote, links=["C1"])


def label(case, evidence) -> FactLabel:
    return FactLabel(kind="성과", links=(case.criterion_id,))


def evidence(quote: str = LINE) -> CandidateEvidence:
    return CandidateEvidence(document_ref="이력서", quote=quote, claim="합성 주장")


def ledger_with(*facts: Fact, extra: str = LINE):
    base = s.ledger(*facts)
    doc = base.documents[0].model_copy(
        update={"text": base.documents[0].text + " " + extra}
    )
    return base.model_copy(update={"documents": [doc]})


# ── new facts ───────────────────────────────────────────


def test_new_facts_are_numbered_after_the_existing_ones():
    ledger = ledger_with(fact("F1"), fact("F4", "C2 3 b"))
    assert next_fact_number(ledger) == 5
    new, ids = add_explored_facts(
        ledger, [evidence()], [FactLabel(kind="성과", links=("C2",))]
    )
    assert ids == ["F5"]
    assert new.facts[:2] == ledger.facts  # unchanged
    assert new.facts[2].model_dump() == {
        "id": "F5",
        "source": "이력서",
        "kind": "성과",
        "claim": "합성 주장",
        "quote": LINE,
        "links": ["C2"],
    }
    assert ledger.facts == [fact("F1"), fact("F4", "C2 3 b")]  # the input is untouched


def test_the_domain_ledger_check_runs_again():
    ledger = ledger_with(fact("F1"))
    with pytest.raises(ValidationError):  # quote not in the document
        add_explored_facts(ledger, [evidence("없는 문장")], [label_for("C2")])
    with pytest.raises(ValidationError):  # no such document in the ledger
        add_explored_facts(
            ledger,
            [CandidateEvidence(document_ref="포트폴리오", quote=LINE, claim="x")],
            [label_for("C2")],
        )


def label_for(criterion: str) -> FactLabel:
    return FactLabel(kind="기술", links=(criterion,))


# ── records and quota ───────────────────────────────────


def record(app: str, round_: int = 1, *, calls: int = 1, tokens: int = 30, **kw):
    return ExplorationRecord(
        application_id=app,
        round=round_,
        criterion_id="C2",
        trigger="사실 충돌",
        decision="explore" if calls else "applicant_limit",
        calls=calls,
        tokens=tokens,
        **kw,
    )


def test_seeded_quota_counts_each_record_once():
    records = [record("A"), record("A"), record("B", tokens=70), record("A", 2)]
    quota = seeded_quota(SETTINGS, [*records, record("C", calls=0, tokens=0)])
    assert quota.applicant_calls == {"A": 2, "B": 1}
    assert (quota.batch_calls, quota.batch_tokens) == (3, 130)
    assert quota.settings is SETTINGS


def test_records_hold_no_free_fields_and_survive_a_checkpoint():
    with pytest.raises(ValidationError):
        ExplorationRecord(**record("A").model_dump(), quote="원문")
    serde = s.serde()
    for value in (
        record("A", added_fact_ids=["F7"]),
        ConflictReview(criterion_id="C2", kind="사실 충돌", note="n", evidence_ids=[]),
    ):
        assert serde.loads_typed(serde.dumps_typed(value)) == value


@pytest.mark.asyncio
async def test_quota_is_seeded_once_per_batch():
    exp = GraphExploration(SETTINGS, lambda docs: None, label)
    seeds = []

    async def seed():
        seeds.append(1)
        return [record("A")]

    first = await exp.quota("batch-1", seed)
    assert await exp.quota("batch-1", seed) is first
    assert seeds == [1] and first.batch_calls == 1
    assert (await exp.quota("batch-2")).batch_calls == 0


# ── explore() with fake explorers ───────────────────────


class Explorer:
    def __init__(self, findings=None, error=None) -> None:
        self.findings, self.error, self.requests = findings, error, []

    async def explore(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.findings


def found(*items: CandidateEvidence, tokens: int = 40) -> EvidenceFindings:
    return EvidenceFindings(
        status=ExplorationStatus.FOUND,
        evidence=items,
        usage=ExplorationUsage(steps=1, tokens=tokens),
    )


DISPUTE = Disagreement(round=1, criterion_id="C2", kind="사실 충돌")
NOTE = ConflictReview(criterion_id="C2", kind="사실 충돌", note="합성 쟁점")


async def explore(explorer, classify=label, recorded=(), ledger=None):
    built = []

    def explorer_for(docs):
        built.append(docs)
        return explorer

    exp = GraphExploration(SETTINGS, explorer_for, classify)
    ledger = ledger or ledger_with(fact("F1"), fact("F2", "C2 3 b"))
    out = await exp.explore(
        "A", 1, ledger, [DISPUTE], [NOTE], list(recorded), await exp.quota("k")
    )
    return (*out, built, await exp.quota("k"))


@pytest.mark.asyncio
async def test_found_evidence_is_added_and_attached_to_the_review():
    explorer = Explorer(found(evidence()))
    ledger, reviews, records, built, quota = await explore(explorer)
    (docs,) = built
    assert isinstance(docs, LedgerDocuments) and docs.application_id == "A"
    (request,) = explorer.requests
    assert request.issue == "합성 쟁점" and request.known_fact_ids == {"F1", "F2"}
    assert request.allowed_documents == {"이력서"}
    assert [f.id for f in ledger.facts] == ["F1", "F2", "F3"]
    assert reviews == [NOTE.model_copy(update={"evidence_ids": ["F3"]})]
    (r,) = records
    assert (r.decision, r.status, r.calls, r.tokens, r.added_fact_ids) == (
        "explore",
        "found",
        1,
        40,
        ["F3"],
    )
    assert (quota.batch_calls, quota.batch_tokens) == (1, 40)


@pytest.mark.asyncio
async def test_a_label_the_ledger_refuses_adds_nothing():
    def bad(case, item):
        return FactLabel(kind="나이", links=("C2",))  # not a fact kind

    ledger, reviews, records, *_ = await explore(Explorer(found(evidence())), bad)
    assert [f.id for f in ledger.facts] == ["F1", "F2"]
    assert reviews == [NOTE]
    (r,) = records
    assert (r.added_fact_ids, r.rejected, r.note) == ([], 1, NOTE_LEDGER_REJECTED)
    assert r.calls == 1  # the call was made and is charged


@pytest.mark.asyncio
async def test_an_explorer_error_is_recorded_with_the_whole_reservation():
    explorer = Explorer(error=RuntimeError("boom"))
    ledger, reviews, records, _, quota = await explore(explorer)
    (r,) = records
    assert (r.status, r.calls, r.tokens) == ("failed", 1, 100)
    assert quota.batch_tokens == 100 and reviews == [NOTE]


@pytest.mark.asyncio
async def test_a_recorded_exploration_is_not_run_again():
    explorer = Explorer(found(evidence()))
    *_, records, built, quota = await explore(explorer, recorded=[record("A")])
    assert explorer.requests == [] and records == []
    assert quota.batch_calls == 0  # seeding is the batch graph's job


@pytest.mark.asyncio
async def test_enough_linked_facts_means_no_call():
    many = [fact(f"F{i}", f"C2 {i % 4 + 1} {i}") for i in range(1, 6)]
    for f in many:
        f.links = ["C2"]
    explorer = Explorer(found(evidence()))
    *_, records, _, _ = await explore(explorer, ledger=ledger_with(*many))
    assert explorer.requests == []
    assert [(r.decision, r.calls) for r in records] == [("enough_evidence", 0)]
