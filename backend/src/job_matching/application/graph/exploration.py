"""Conditional Deep Agent exploration in the consensus subgraph (WBS 3.9).

``GraphDeps.exploration`` is ``None`` by default and the consensus subgraph is
then built exactly as before. With a ``GraphExploration`` the review step is
split so exploration sits between the Screening/Chair notes and the owner's
re-grade, as its own checkpointed node:

    detect ─▶ review ─▶ explore ─▶ reevaluate ─▶ detect …

The pieces whose values are undecided policy are all injected, none has a
default: the call conditions, eligible criteria, limits, budget and timeout
(``ExplorationSettings``), the explorer prompt (inside ``explorer_for``) and
the rule that turns verified evidence into a ledger ``Fact`` (``classify``:
fact kind and criterion links).

- The explorer is built per applicant from that applicant's masked documents
  (``explorer_for(LedgerDocuments(...))``) and the same documents re-verify
  what it returns (``ConditionalExplorer`` / ``verify``).
- Verified evidence becomes new facts numbered after the existing ones; the
  domain ``Ledger`` validation runs again and existing facts never change. The
  new IDs are added to that criterion's ``ConflictReview.evidence_ids``.
- Every decision is recorded as an ``ExplorationRecord`` (append-only State,
  no document text). The in-memory ``ExplorationQuota`` of a batch is seeded
  from these records, so a resumed batch keeps counting calls and tokens, and
  an exploration already recorded is not run again.
- The explorer runs inside the node, so the node's RunnableConfig (callbacks,
  metadata) reaches the agent through LangChain's context: it is traced by the
  same tracer under the same metadata-only rules.

Grades, scores, ranking and selection are untouched: the owner re-grades.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_matching.application.contracts import ConflictReview
from job_matching.application.deep_agent import CandidateEvidence
from job_matching.application.evidence_exploration import (
    ConditionalExplorer,
    Decision,
    ExplorationCase,
    ExplorationQuota,
    ExplorationSettings,
    LedgerDocuments,
    MaskedDocuments,
)
from job_matching.application.ports import EvidenceExplorer
from job_matching.domain.state import (
    CriterionId,
    Disagreement,
    Fact,
    FactKind,
    Ledger,
)

NOTE_LEDGER_REJECTED = "verified evidence did not pass the ledger check"


@dataclass(frozen=True)
class FactLabel:
    """Fact kind and criterion links for one verified passage (undecided rule)."""

    kind: FactKind
    links: tuple[CriterionId, ...]


# (case, verified evidence) -> label. Injected: who decides is not agreed yet.
FactClassifier = Callable[[ExplorationCase, CandidateEvidence], FactLabel]
# Builds the explorer for one applicant's masked documents.
ExplorerFor = Callable[[MaskedDocuments], EvidenceExplorer]


class ExplorationRecord(BaseModel):
    """One exploration decision of one criterion in one round. No document text.

    ``calls`` and ``tokens`` are what the batch quota was charged: tokens are
    the reported usage, or the whole per-call budget when usage is unknown
    (error, timeout), as ``ExplorationQuota`` settles them.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    application_id: str
    round: int = Field(ge=1)
    criterion_id: CriterionId
    trigger: str
    decision: str  # Decision value; a plain string keeps checkpoints simple
    status: str | None = None  # ExplorationStatus value; None when not called
    calls: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    rejected: int = Field(default=0, ge=0)
    added_fact_ids: list[str] = []
    note: str = ""  # fixed strings only

    @property
    def key(self) -> tuple[str, int, str]:
        return (self.application_id, self.round, self.criterion_id)


def seeded_quota(
    settings: ExplorationSettings, records: Iterable[ExplorationRecord]
) -> ExplorationQuota:
    """A batch quota that continues from recorded usage (each record once)."""
    unique = {r.key: r for r in records}
    applicant_calls: dict[str, int] = {}
    for r in unique.values():
        if r.calls:
            applicant_calls[r.application_id] = (
                applicant_calls.get(r.application_id, 0) + r.calls
            )
    return ExplorationQuota(
        settings,
        applicant_calls=applicant_calls,
        batch_calls=sum(r.calls for r in unique.values()),
        batch_tokens=sum(r.tokens for r in unique.values()),
    )


_FACT_NUMBER = re.compile(r"F(\d+)")


def next_fact_number(ledger: Ledger) -> int:
    numbers = [
        int(m.group(1)) for f in ledger.facts if (m := _FACT_NUMBER.fullmatch(f.id))
    ]
    return max(numbers, default=0) + 1


def add_explored_facts(
    ledger: Ledger,
    evidence: Iterable[CandidateEvidence],
    labels: Iterable[FactLabel],
) -> tuple[Ledger, list[str]]:
    """Append verified evidence as new facts; existing facts keep their IDs.

    The result is a new ``Ledger``, so the domain checks (quote in the source,
    unique IDs, masked documents) run again. Raises ``ValidationError`` when
    they fail; the caller keeps the old ledger.
    """
    start = next_fact_number(ledger)
    facts = [
        Fact(
            id=f"F{start + i}",
            source=item.document_ref,  # LedgerDocuments: reference == document kind
            kind=label.kind,
            claim=item.claim,
            quote=item.quote,
            links=list(label.links),
        )
        for i, (item, label) in enumerate(zip(evidence, labels, strict=True))
    ]
    new = Ledger(
        documents=ledger.documents,
        facts=[*ledger.facts, *facts],
        min_text_chars=ledger.min_text_chars,
    )
    return new, [f.id for f in facts]


@dataclass(frozen=True)
class GraphExploration:
    """Everything the graph needs to explore. Built by wiring, only when enabled."""

    settings: ExplorationSettings
    explorer_for: ExplorerFor
    classify: FactClassifier
    # Batch key (checkpoint thread) -> quota. Process memory; locks stay out of State.
    _quotas: dict[object, ExplorationQuota] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, init=False, repr=False, compare=False
    )

    async def quota(
        self,
        key: object,
        seed: Callable[[], Awaitable[Iterable[ExplorationRecord]]] | None = None,
    ) -> ExplorationQuota:
        """The batch's quota; the first use in this process seeds it from records."""
        async with self._lock:
            if key not in self._quotas:
                records = await seed() if seed is not None else ()
                self._quotas[key] = seeded_quota(self.settings, records)
            return self._quotas[key]

    async def explore(
        self,
        application_id: str,
        round_: int,
        ledger: Ledger,
        disputed: list[Disagreement],
        reviews: list[ConflictReview],
        recorded: Iterable[ExplorationRecord],
        quota: ExplorationQuota,
    ) -> tuple[Ledger, list[ConflictReview], list[ExplorationRecord]]:
        """Explore each disputed criterion the settings allow, in order.

        Returns the (possibly extended) ledger, the reviews with the new fact
        IDs attached, and one new record per criterion not recorded before.
        """
        done = {r.key for r in recorded}
        documents = LedgerDocuments(application_id, ledger)
        conditional = ConditionalExplorer(self.explorer_for(documents), self.settings)
        notes = {r.criterion_id: r for r in reviews}
        records: list[ExplorationRecord] = []
        for d in disputed:
            if (application_id, round_, d.criterion_id) in done:
                continue
            note = notes.get(d.criterion_id)
            if note is None:
                continue
            case = ExplorationCase(
                application_id=application_id,
                criterion_id=d.criterion_id,
                trigger=d.kind,
                issue=note.note,
                allowed_documents=frozenset(doc.kind for doc in ledger.documents),
                linked_fact_ids=frozenset(
                    f.id for f in ledger.facts if d.criterion_id in f.links
                ),
                known_fact_ids=frozenset(f.id for f in ledger.facts),
            )
            outcome = await conditional.explore_if_needed(case, documents, quota)
            added: list[str] = []
            rejected, note_text = outcome.rejected, outcome.note
            if outcome.evidence:
                try:
                    labels = [self.classify(case, e) for e in outcome.evidence]
                    ledger, added = add_explored_facts(ledger, outcome.evidence, labels)
                except (ValidationError, ValueError):
                    rejected += len(outcome.evidence)
                    note_text = NOTE_LEDGER_REJECTED
            if added:
                notes[d.criterion_id] = note.model_copy(
                    update={"evidence_ids": [*note.evidence_ids, *added]}
                )
            charged = outcome.called and outcome.decision is Decision.EXPLORE
            tokens = 0
            if charged:
                tokens = (
                    outcome.tokens
                    if outcome.tokens is not None
                    else self.settings.budget.max_tokens
                )
            records.append(
                ExplorationRecord(
                    application_id=application_id,
                    round=round_,
                    criterion_id=d.criterion_id,
                    trigger=d.kind,
                    decision=outcome.decision.value,
                    status=outcome.status.value if outcome.status else None,
                    calls=1 if charged else 0,
                    tokens=tokens,
                    rejected=rejected,
                    added_fact_ids=added,
                    note=note_text,
                )
            )
        updated = [notes.get(r.criterion_id, r) for r in reviews]
        return ledger, updated, records


__all__ = [
    "ExplorationRecord",
    "ExplorerFor",
    "FactClassifier",
    "FactLabel",
    "GraphExploration",
    "add_explored_facts",
    "next_fact_number",
    "seeded_quota",
]
