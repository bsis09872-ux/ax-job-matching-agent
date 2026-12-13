"""Conditional exploration: decision, quota, re-verification, disabled default.

Offline with fake explorers; every value below is a synthetic test value, not
policy.
"""

import asyncio

import pytest

from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    EvidenceRequest,
    ExplorationBudget,
    ExplorationStatus,
    ExplorationUsage,
)
from job_matching.application.evidence_exploration import (
    NOTE_EXPLORER_ERROR,
    NOTE_NOT_CONFIGURED,
    NOTE_TIMEOUT,
    NOTE_UNVERIFIED,
    ConditionalExplorer,
    Decision,
    ExplorationCase,
    ExplorationQuota,
    ExplorationSettings,
    LedgerDocuments,
    QuotaView,
    decide,
    verify,
)
from job_matching.domain.state import Document, Ledger
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer

APP = "app-synthetic-1"
OTHER = "app-synthetic-2"
RESUME_TEXT = "경력\n가상회사에서 데이터 파이프라인을 2년간 운영했다.\n자격 없음"
PORTFOLIO_TEXT = "프로젝트\n가상 추천 시스템의 배치 작업을 설계했다."
OTHER_TEXT = "다른 지원자의 비공개 경력 문장"
GOOD = CandidateEvidence(
    document_ref="이력서",
    quote="데이터 파이프라인을 2년간 운영했다.",
    claim="데이터 파이프라인 운영 경험",
)
NONE_USED = QuotaView(applicant_calls=0, batch_calls=0, batch_tokens=0)


def budget(**overrides) -> ExplorationBudget:
    values = dict(
        max_steps=5,
        timeout_seconds=5.0,
        max_tokens=100,
        allowed_tools=frozenset({"read_document"}),
    )
    values.update(overrides)
    return ExplorationBudget(**values)


def settings(**overrides) -> ExplorationSettings:
    values = dict(
        eligible_criteria=frozenset({"C1", "C2"}),
        triggers=frozenset({"정보 부족", "unknown"}),
        max_linked_facts=0,
        max_calls_per_applicant=2,
        max_calls_per_batch=3,
        max_batch_tokens=1_000,
        call_timeout_seconds=1.0,
        budget=budget(),
    )
    values.update(overrides)
    return ExplorationSettings(**values)


def case(**overrides) -> ExplorationCase:
    values = dict(
        application_id=APP,
        criterion_id="C1",
        trigger="unknown",
        issue="합성 쟁점",
        allowed_documents=frozenset({"이력서", "포트폴리오"}),
    )
    values.update(overrides)
    return ExplorationCase(**values)


def ledger(application_docs=True) -> Ledger:
    docs = [Document(kind="이력서", text=RESUME_TEXT, masked=True)]
    if application_docs:
        docs.append(Document(kind="포트폴리오", text=PORTFOLIO_TEXT, masked=True))
    return Ledger(documents=docs, facts=[], min_text_chars=1)


def documents() -> LedgerDocuments:
    return LedgerDocuments(APP, ledger())


def found(*items: CandidateEvidence, tokens: int = 10) -> EvidenceFindings:
    return EvidenceFindings(
        status=ExplorationStatus.FOUND,
        evidence=items,
        usage=ExplorationUsage(steps=1, tokens=tokens),
    )


class FakeExplorer:
    """Returns scripted findings (or raises / sleeps) and records requests."""

    def __init__(self, findings=None, error=None, delay=0.0):
        self.findings = findings or found(GOOD)
        self.error = error
        self.delay = delay
        self.requests = []

    async def explore(self, request):
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.findings


async def run(explorer, cfg=None, the_case=None, quota=None, docs=None):
    service = ConditionalExplorer(explorer, cfg)
    quota = quota if quota is not None else service.new_quota()
    return await service.explore_if_needed(
        the_case or case(), docs or documents(), quota
    )


# ── settings: injected, validated, no defaults ─────────


def test_settings_have_no_defaults():
    with pytest.raises(TypeError):
        ExplorationSettings()  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "overrides",
    [
        {"eligible_criteria": frozenset()},
        {"eligible_criteria": frozenset({"C9"})},
        {"triggers": frozenset()},
        {"triggers": frozenset({"시스템 오류"})},
        {"triggers": frozenset({"정책 충돌"})},
        {"max_linked_facts": -1},
        {"max_calls_per_applicant": 0},
        {"max_calls_per_batch": 0},
        {"max_batch_tokens": 99},
        {"call_timeout_seconds": 0},
    ],
)
def test_settings_reject_invalid_values(overrides):
    with pytest.raises(ValueError):
        settings(**overrides)


# ── decide: deterministic call condition ───────────────


def test_decide_explores_when_every_condition_holds():
    assert decide(case(), settings(), NONE_USED) is Decision.EXPLORE


@pytest.mark.parametrize(
    ("the_case", "used", "expected"),
    [
        (case(trigger="해석 충돌"), NONE_USED, Decision.TRIGGER_NOT_ALLOWED),
        (case(criterion_id="C3"), NONE_USED, Decision.CRITERION_NOT_ELIGIBLE),
        (
            case(linked_fact_ids=frozenset({"F1"})),
            NONE_USED,
            Decision.ENOUGH_EVIDENCE,
        ),
        (case(), QuotaView(2, 2, 200), Decision.APPLICANT_LIMIT),
        (case(), QuotaView(0, 3, 300), Decision.BATCH_LIMIT),
        (case(), QuotaView(0, 1, 901), Decision.TOKEN_BUDGET),
    ],
)
def test_decide_refuses_when_a_condition_fails(the_case, used, expected):
    assert decide(the_case, settings(), used) is expected


def test_decide_without_settings_is_disabled():
    assert decide(case(), None, NONE_USED) is Decision.DISABLED


def test_linked_fact_threshold_is_inclusive():
    cfg = settings(max_linked_facts=1)
    assert decide(case(linked_fact_ids=frozenset({"F1"})), cfg, NONE_USED) is (
        Decision.EXPLORE
    )


# ── disabled by default ────────────────────────────────


@pytest.mark.asyncio
async def test_disabled_by_default_never_calls_the_explorer():
    explorer = FakeExplorer()
    service = ConditionalExplorer(explorer)
    assert service.new_quota() is None
    outcome = await service.explore_if_needed(case(), documents(), None)
    assert outcome.decision is Decision.DISABLED
    assert outcome.note == NOTE_NOT_CONFIGURED
    assert not outcome.called and outcome.evidence == ()
    assert explorer.requests == []


@pytest.mark.asyncio
async def test_null_explorer_is_refunded_and_reported_disabled():
    cfg = settings()
    quota = ExplorationQuota(cfg)
    outcome = await run(NullEvidenceExplorer(), cfg, quota=quota)
    assert outcome.decision is Decision.DISABLED
    assert outcome.evidence == ()
    assert quota.view(APP) == NONE_USED


@pytest.mark.asyncio
async def test_quota_from_other_settings_is_refused():
    with pytest.raises(ValueError):
        await run(FakeExplorer(), settings(), quota=ExplorationQuota(settings()))


# ── condition true / false through the service ─────────


@pytest.mark.asyncio
async def test_condition_true_calls_and_keeps_verified_evidence():
    explorer = FakeExplorer()
    cfg = settings()
    the_case = case(known_fact_ids=frozenset({"F1"}))
    outcome = await run(explorer, cfg, the_case)
    assert outcome.decision is Decision.EXPLORE
    assert outcome.status is ExplorationStatus.FOUND
    assert outcome.evidence == (GOOD,)
    assert outcome.rejected == 0
    assert outcome.tokens == 10
    (request,) = explorer.requests
    assert request.application_id == APP
    assert request.criterion_id == "C1"
    assert request.allowed_documents == the_case.allowed_documents
    assert request.known_fact_ids == frozenset({"F1"})
    assert request.budget == cfg.budget


@pytest.mark.asyncio
async def test_condition_false_does_not_call():
    explorer = FakeExplorer()
    outcome = await run(explorer, settings(), case(criterion_id="C5"))
    assert outcome.decision is Decision.CRITERION_NOT_ELIGIBLE
    assert not outcome.called
    assert explorer.requests == []


# ── limits and budget ──────────────────────────────────


@pytest.mark.asyncio
async def test_per_applicant_limit_is_exhausted():
    cfg = settings(max_calls_per_applicant=1)
    explorer = FakeExplorer()
    quota = ExplorationQuota(cfg)
    first = await run(explorer, cfg, quota=quota)
    second = await run(explorer, cfg, case(criterion_id="C2"), quota=quota)
    other = await run(
        explorer,
        cfg,
        case(application_id=OTHER),
        quota=quota,
        docs=LedgerDocuments(OTHER, ledger()),
    )
    assert first.decision is Decision.EXPLORE
    assert second.decision is Decision.APPLICANT_LIMIT
    assert other.decision is Decision.EXPLORE
    assert len(explorer.requests) == 2


@pytest.mark.asyncio
async def test_batch_limit_holds_under_concurrency():
    cfg = settings(max_calls_per_applicant=5, max_calls_per_batch=2)
    explorer = FakeExplorer(delay=0.01)
    quota = ExplorationQuota(cfg)
    outcomes = await asyncio.gather(
        *(run(explorer, cfg, quota=quota) for _ in range(5))
    )
    decisions = [o.decision for o in outcomes]
    assert decisions.count(Decision.EXPLORE) == 2
    assert decisions.count(Decision.BATCH_LIMIT) == 3
    assert len(explorer.requests) == 2


@pytest.mark.asyncio
async def test_token_budget_reserves_then_settles_reported_usage():
    cfg = settings(
        max_calls_per_applicant=9, max_calls_per_batch=9, max_batch_tokens=250
    )
    quota = ExplorationQuota(cfg)
    explorer = FakeExplorer(findings=found(GOOD, tokens=80))
    first = await run(explorer, cfg, quota=quota)
    assert first.decision is Decision.EXPLORE
    assert quota.batch_tokens == 80
    second = await run(explorer, cfg, quota=quota)
    assert second.decision is Decision.EXPLORE
    assert quota.batch_tokens == 160
    # 160 used + 100 reserved for the next call > 250
    third = await run(explorer, cfg, quota=quota)
    assert third.decision is Decision.TOKEN_BUDGET
    assert len(explorer.requests) == 2


@pytest.mark.asyncio
async def test_error_keeps_the_full_reservation_and_returns_no_evidence():
    cfg = settings()
    quota = ExplorationQuota(cfg)
    outcome = await run(FakeExplorer(error=RuntimeError("boom")), cfg, quota=quota)
    assert outcome.status is ExplorationStatus.FAILED
    assert outcome.note == NOTE_EXPLORER_ERROR
    assert outcome.evidence == ()
    assert quota.view(APP) == QuotaView(1, 1, cfg.budget.max_tokens)


@pytest.mark.asyncio
async def test_call_timeout_is_enforced_here():
    cfg = settings(call_timeout_seconds=0.01)
    quota = ExplorationQuota(cfg)
    outcome = await run(FakeExplorer(delay=1.0), cfg, quota=quota)
    assert outcome.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert outcome.note == NOTE_TIMEOUT
    assert outcome.evidence == ()
    assert quota.batch_tokens == cfg.budget.max_tokens


@pytest.mark.asyncio
async def test_findings_over_the_call_budget_are_not_trusted():
    explorer = FakeExplorer(findings=found(GOOD, tokens=101))
    outcome = await run(explorer, settings())
    assert outcome.status is ExplorationStatus.NOT_FOUND
    assert outcome.note == NOTE_UNVERIFIED
    assert outcome.evidence == ()
    assert outcome.rejected == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [ExplorationStatus.NOT_FOUND, ExplorationStatus.BUDGET_EXHAUSTED]
)
async def test_non_found_status_passes_through_without_evidence(status):
    explorer = FakeExplorer(findings=EvidenceFindings(status=status, note="x"))
    outcome = await run(explorer, settings())
    assert outcome.status is status
    assert outcome.evidence == ()
    assert outcome.note == ""  # the explorer's note is never passed on


# ── re-verification ────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        # fabricated quote: not in the resume
        GOOD.model_copy(update={"quote": "가상회사에서 10년간 팀을 이끌었다."}),
        # another applicant's text
        GOOD.model_copy(update={"quote": OTHER_TEXT}),
        # document the request did not allow
        GOOD.model_copy(update={"document_ref": "자기소개서"}),
        # quote from the portfolio attributed to the resume
        GOOD.model_copy(update={"quote": "배치 작업을 설계했다."}),
    ],
    ids=["fabricated", "foreign-text", "foreign-ref", "wrong-document"],
)
async def test_unverifiable_evidence_is_rejected(bad):
    outcome = await run(FakeExplorer(findings=found(GOOD, bad)), settings())
    assert outcome.status is ExplorationStatus.FOUND
    assert outcome.evidence == (GOOD,)
    assert outcome.rejected == 1


@pytest.mark.asyncio
async def test_only_unverifiable_evidence_becomes_not_found():
    bad = GOOD.model_copy(update={"quote": "지어낸 문장"})
    outcome = await run(FakeExplorer(findings=found(bad)), settings())
    assert outcome.status is ExplorationStatus.NOT_FOUND
    assert outcome.note == NOTE_UNVERIFIED
    assert outcome.evidence == ()
    assert outcome.rejected == 1


@pytest.mark.asyncio
async def test_documents_of_another_applicant_are_never_used():
    # The source belongs to OTHER: nothing can be verified for APP.
    other_docs = LedgerDocuments(OTHER, ledger())
    outcome = await run(FakeExplorer(), settings(), docs=other_docs)
    assert outcome.evidence == ()
    assert outcome.rejected == 1


def test_verify_rejects_a_request_for_another_applicant():
    cfg = settings()
    request = EvidenceRequest(
        application_id=OTHER,
        criterion_id="C1",
        issue="x",
        allowed_documents=frozenset({"이력서"}),
        budget=cfg.budget,
    )
    kept, rejected = verify(APP, request, found(GOOD), documents())
    assert kept == () and rejected == 1


def test_verify_rejects_unmasked_documents():
    class Unmasked:
        def get(self, application_id, document_ref):
            return Document(kind="이력서", text=RESUME_TEXT, masked=False)

    request = EvidenceRequest(
        application_id=APP,
        criterion_id="C1",
        issue="x",
        allowed_documents=frozenset({"이력서"}),
        budget=settings().budget,
    )
    kept, rejected = verify(APP, request, found(GOOD), Unmasked())
    assert kept == () and rejected == 1


@pytest.mark.asyncio
async def test_duplicate_evidence_is_kept_once():
    outcome = await run(FakeExplorer(findings=found(GOOD, GOOD)), settings())
    assert outcome.evidence == (GOOD,)
    assert outcome.rejected == 0


def test_ledger_documents_answer_only_for_their_applicant():
    docs = LedgerDocuments(APP, ledger(application_docs=False))
    assert docs.get(APP, "이력서").text == RESUME_TEXT
    assert docs.get(APP, "포트폴리오") is None
    assert docs.get(OTHER, "이력서") is None
