"""Conditional Deep Agent evidence exploration (WBS 3.9): when to call, and what to keep.

The consensus subgraph calls this through ``graph/exploration.py`` when
``GraphDeps.exploration`` is set (off by default; see the architecture guide,
Deep Agent section). The pieces are:

- ``ExplorationSettings``: call conditions, call limits, token budget and
  timeout. Every value is undecided policy, so no field has a default and the
  caller must inject all of them (same pattern as ``GraphSettings``).
- ``decide``: a pure, deterministic check of one ``ExplorationCase`` against
  the settings and the quota used so far.
- ``ExplorationQuota``: per-applicant and per-batch call counts and the batch
  token budget, reserved before a call and settled after it.
- ``ConditionalExplorer``: decides, calls the ``EvidenceExplorer`` port, then
  re-verifies every returned item against this applicant's masked documents.

Without settings (the default) nothing is ever called: every case ends as
``DISABLED``. The explorer only proposes passages. It has no say over grades,
scores, ranking, selection or publishing; anything it returns that cannot be
traced to a verbatim passage of this applicant's own masked document is
dropped, and an empty result leaves the criterion's state as it was.
"""

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol, get_args

from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    EvidenceRequest,
    ExplorationBudget,
    ExplorationStatus,
    usable_evidence,
)
from job_matching.application.ports import EvidenceExplorer
from job_matching.domain.state import CRITERIA, CriterionId, Document, Ledger

# Situations a policy may allow exploration for. "정책 충돌" and "시스템 오류" are
# not here on purpose: ROUTES sends them to people and reprocessing.
ExplorationTrigger = Literal[
    "사실 충돌", "해석 충돌", "정보 부족", "unknown", "검토 필요"
]
TRIGGERS: frozenset[str] = frozenset(get_args(ExplorationTrigger))

NOTE_NOT_CONFIGURED = "exploration is not configured"
NOTE_EXPLORER_DISABLED = "explorer reported disabled"
NOTE_EXPLORER_ERROR = "explorer raised an error"
NOTE_TIMEOUT = "explorer exceeded the call timeout"
NOTE_UNVERIFIED = "returned evidence did not match this applicant's documents"


class Decision(StrEnum):
    """Why a case was or was not explored. Only EXPLORE calls the explorer."""

    EXPLORE = "explore"
    DISABLED = "disabled"
    TRIGGER_NOT_ALLOWED = "trigger_not_allowed"
    CRITERION_NOT_ELIGIBLE = "criterion_not_eligible"
    ENOUGH_EVIDENCE = "enough_evidence"
    APPLICANT_LIMIT = "applicant_limit"
    BATCH_LIMIT = "batch_limit"
    TOKEN_BUDGET = "token_budget"


@dataclass(frozen=True)
class ExplorationSettings:
    """Policy for when and how much to explore. No defaults: values are undecided.

    eligible_criteria       criteria exploration may run for
    triggers                situations that may start exploration
    max_linked_facts        explore only while a criterion has at most this many
                            linked ledger facts ("insufficient evidence")
    max_calls_per_applicant explorer calls per applicant
    max_calls_per_batch     explorer calls per batch
    max_batch_tokens        tokens per batch; each call reserves budget.max_tokens
    call_timeout_seconds    wall-clock limit around one explorer call, enforced
                            here independently of the adapter's own limit
    budget                  per-call limits handed to the explorer
    """

    eligible_criteria: frozenset[CriterionId]
    triggers: frozenset[ExplorationTrigger]
    max_linked_facts: int
    max_calls_per_applicant: int
    max_calls_per_batch: int
    max_batch_tokens: int
    call_timeout_seconds: float
    budget: ExplorationBudget

    def __post_init__(self) -> None:
        if not self.eligible_criteria or not self.eligible_criteria <= set(CRITERIA):
            raise ValueError("eligible_criteria must name known criteria")
        if not self.triggers or not self.triggers <= TRIGGERS:
            raise ValueError("triggers must be a non-empty subset of TRIGGERS")
        if self.max_linked_facts < 0:
            raise ValueError("max_linked_facts must be >= 0")
        if self.max_calls_per_applicant < 1 or self.max_calls_per_batch < 1:
            raise ValueError("call limits must be >= 1")
        if self.max_batch_tokens < self.budget.max_tokens:
            raise ValueError("max_batch_tokens must cover at least one call")
        if not self.call_timeout_seconds > 0:
            raise ValueError("call_timeout_seconds must be > 0")


@dataclass(frozen=True)
class ExplorationCase:
    """One criterion of one applicant that might need more evidence."""

    application_id: str
    criterion_id: CriterionId
    trigger: ExplorationTrigger
    issue: str  # issue summary handed to the explorer; no document text needed
    allowed_documents: frozenset[str]  # this applicant's masked document refs
    linked_fact_ids: frozenset[str] = frozenset()
    known_fact_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class QuotaView:
    """What has been used so far, as seen by ``decide``."""

    applicant_calls: int
    batch_calls: int
    batch_tokens: int


def decide(
    case: ExplorationCase,
    settings: ExplorationSettings | None,
    used: QuotaView,
) -> Decision:
    """Deterministic: same case, settings and usage give the same decision."""
    if settings is None:
        return Decision.DISABLED
    if case.trigger not in settings.triggers:
        return Decision.TRIGGER_NOT_ALLOWED
    if case.criterion_id not in settings.eligible_criteria:
        return Decision.CRITERION_NOT_ELIGIBLE
    if len(case.linked_fact_ids) > settings.max_linked_facts:
        return Decision.ENOUGH_EVIDENCE
    if used.applicant_calls >= settings.max_calls_per_applicant:
        return Decision.APPLICANT_LIMIT
    if used.batch_calls >= settings.max_calls_per_batch:
        return Decision.BATCH_LIMIT
    if used.batch_tokens + settings.budget.max_tokens > settings.max_batch_tokens:
        return Decision.TOKEN_BUDGET
    return Decision.EXPLORE


@dataclass
class ExplorationQuota:
    """Call counts and tokens of one batch, shared by its applicants.

    A call reserves one call and ``budget.max_tokens`` tokens before it starts,
    so concurrent applicants never overrun a limit; afterwards the reservation
    is settled with the tokens the explorer reported. A call whose usage is
    unknown (error, timeout) keeps the whole reservation. A DISABLED answer is
    refunded. Lives in memory (the lock cannot be checkpointed); the graph
    seeds a resumed batch's quota from the exploration records in State.
    """

    settings: ExplorationSettings
    applicant_calls: dict[str, int] = field(default_factory=dict)
    batch_calls: int = 0
    batch_tokens: int = 0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def view(self, application_id: str) -> QuotaView:
        return QuotaView(
            applicant_calls=self.applicant_calls.get(application_id, 0),
            batch_calls=self.batch_calls,
            batch_tokens=self.batch_tokens,
        )

    async def reserve(self, case: ExplorationCase) -> Decision:
        async with self._lock:
            decision = decide(case, self.settings, self.view(case.application_id))
            if decision is Decision.EXPLORE:
                app = case.application_id
                self.applicant_calls[app] = self.applicant_calls.get(app, 0) + 1
                self.batch_calls += 1
                self.batch_tokens += self.settings.budget.max_tokens
            return decision

    async def settle(self, case: ExplorationCase, tokens: int | None) -> None:
        """Replace the reservation with the reported tokens (None keeps it)."""
        if tokens is None:
            return
        async with self._lock:
            self.batch_tokens += tokens - self.settings.budget.max_tokens

    async def refund(self, case: ExplorationCase) -> None:
        async with self._lock:
            app = case.application_id
            self.applicant_calls[app] -= 1
            self.batch_calls -= 1
            self.batch_tokens -= self.settings.budget.max_tokens


class MaskedDocuments(Protocol):
    """Masked documents by applicant and reference; ``None`` if not theirs.

    Same shape as the adapter's ``MaskedDocumentSource``, declared here so the
    application layer does not import infrastructure.
    """

    def get(self, application_id: str, document_ref: str) -> Document | None: ...


@dataclass(frozen=True)
class LedgerDocuments:
    """The masked documents of one applicant's ledger, keyed by document kind.

    The document reference format is undecided; until it is agreed the ledger's
    document kind (이력서, 포트폴리오) serves as the reference. Asking for any
    other application returns ``None``.
    """

    application_id: str
    ledger: Ledger

    def get(self, application_id: str, document_ref: str) -> Document | None:
        if application_id != self.application_id:
            return None
        for document in self.ledger.documents:
            if document.kind == document_ref:
                return document
        return None


def verify(
    application_id: str,
    request: EvidenceRequest,
    findings: EvidenceFindings,
    documents: MaskedDocuments,
) -> tuple[tuple[CandidateEvidence, ...], int]:
    """(kept evidence, number rejected), re-checked against the source.

    An item is kept only if the request belongs to this applicant, the findings
    pass ``usable_evidence`` (FOUND, within budget, allowed document), the
    document exists for this applicant and is masked, and the quote appears in
    it verbatim. The adapter checks this too; it is repeated here because the
    explorer is a port and any implementation may be wrong.
    """
    if request.application_id != application_id:
        return (), len(findings.evidence)
    usable = set(usable_evidence(request, findings))
    kept: list[CandidateEvidence] = []
    for item in findings.evidence:
        if item not in usable or not item.quote.strip() or not item.claim.strip():
            continue
        document = documents.get(application_id, item.document_ref)
        if document is None or not document.masked or item.quote not in document.text:
            continue
        kept.append(item)
    unique = tuple(dict.fromkeys(kept))
    return unique, len(findings.evidence) - len(kept)


@dataclass(frozen=True)
class ExplorationOutcome:
    """What the graph may use. ``evidence`` is empty unless verified.

    ``status`` is None when the explorer was not called. Notes are fixed
    strings without document text. Grades, scores and ranking are absent on
    purpose; the owner re-evaluates with the verified evidence.
    """

    decision: Decision
    status: ExplorationStatus | None = None
    evidence: tuple[CandidateEvidence, ...] = ()
    rejected: int = 0
    tokens: int | None = None
    note: str = ""

    @property
    def called(self) -> bool:
        return self.status is not None


@dataclass(frozen=True)
class ConditionalExplorer:
    """Calls the explorer only when ``decide`` says so, and verifies its answer.

    ``settings=None`` (the default) disables exploration: no case is explored
    and the explorer is never called. A raised error or a call timeout is
    reported as FAILED or BUDGET_EXHAUSTED with no evidence; retrying or sending
    the criterion to a person is the caller's (undecided) policy.
    """

    explorer: EvidenceExplorer
    settings: ExplorationSettings | None = None

    def new_quota(self) -> ExplorationQuota | None:
        """A fresh per-batch quota, or None when disabled."""
        return None if self.settings is None else ExplorationQuota(self.settings)

    async def explore_if_needed(
        self,
        case: ExplorationCase,
        documents: MaskedDocuments,
        quota: ExplorationQuota | None,
    ) -> ExplorationOutcome:
        settings = self.settings
        if settings is None or quota is None:
            return ExplorationOutcome(Decision.DISABLED, note=NOTE_NOT_CONFIGURED)
        if quota.settings is not settings:
            raise ValueError("quota was made for different settings")
        decision = await quota.reserve(case)
        if decision is not Decision.EXPLORE:
            return ExplorationOutcome(decision)

        request = EvidenceRequest(
            application_id=case.application_id,
            criterion_id=case.criterion_id,
            issue=case.issue,
            allowed_documents=case.allowed_documents,
            known_fact_ids=case.known_fact_ids,
            budget=settings.budget,
        )
        try:
            async with asyncio.timeout(settings.call_timeout_seconds):
                findings = await self.explorer.explore(request)
        except TimeoutError:
            await quota.settle(case, None)
            return ExplorationOutcome(
                decision, ExplorationStatus.BUDGET_EXHAUSTED, note=NOTE_TIMEOUT
            )
        except Exception:
            await quota.settle(case, None)
            return ExplorationOutcome(
                decision, ExplorationStatus.FAILED, note=NOTE_EXPLORER_ERROR
            )

        if findings.status is ExplorationStatus.DISABLED:
            await quota.refund(case)
            return ExplorationOutcome(
                Decision.DISABLED, findings.status, note=NOTE_EXPLORER_DISABLED
            )
        tokens = findings.usage.tokens
        await quota.settle(case, tokens)
        evidence, rejected = verify(case.application_id, request, findings, documents)
        # The explorer's own note is not passed on: a port implementation could
        # put document text there. Outcome notes are this module's fixed strings.
        status, note = findings.status, ""
        if status is ExplorationStatus.FOUND and not evidence:
            status, note = ExplorationStatus.NOT_FOUND, NOTE_UNVERIFIED
        return ExplorationOutcome(decision, status, evidence, rejected, tokens, note)


__all__ = [
    "TRIGGERS",
    "ConditionalExplorer",
    "Decision",
    "ExplorationCase",
    "ExplorationOutcome",
    "ExplorationQuota",
    "ExplorationSettings",
    "ExplorationTrigger",
    "LedgerDocuments",
    "MaskedDocuments",
    "QuotaView",
    "decide",
    "verify",
]
