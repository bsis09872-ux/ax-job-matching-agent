"""Deep Agent boundary: request, budget, findings and how findings may be used.

The consensus subgraph may call a Deep Agent only after fact or interpretation
conflict handling decides more evidence is needed. The Deep Agent searches the
documents it is allowed to see and returns candidate evidence. It has no
authority over grades, scores, ranking, selection or publishing: none of these
contracts carries such a field, and unknown fields are rejected.

Candidate evidence still has to pass the domain layer's evidence ledger checks
before an owner re-evaluates. When nothing usable comes back, the criterion
keeps its Unknown or review-needed state.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExplorationBudget(_Contract):
    """Limits for one exploration. Values come from policy data, not code."""

    max_steps: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0)
    max_tokens: int = Field(gt=0)
    allowed_tools: frozenset[str]


class EvidenceRequest(_Contract):
    application_id: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    issue: str = Field(min_length=1, description="Issue summary from conflict handling")
    allowed_documents: frozenset[str] = Field(
        min_length=1, description="Masked document references for this applicant only"
    )
    known_fact_ids: frozenset[str] = frozenset()
    budget: ExplorationBudget


class ExplorationStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    BUDGET_EXHAUSTED = "budget_exhausted"
    FAILED = "failed"
    DISABLED = "disabled"


class CandidateEvidence(_Contract):
    document_ref: str = Field(min_length=1)
    quote: str = Field(min_length=1, description="Verbatim passage from the document")
    claim: str = Field(min_length=1, description="One factual statement, no grade")


class ExplorationUsage(_Contract):
    steps: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    elapsed_seconds: float = Field(default=0, ge=0)


class EvidenceFindings(_Contract):
    status: ExplorationStatus
    evidence: tuple[CandidateEvidence, ...] = ()
    note: str = ""
    usage: ExplorationUsage = ExplorationUsage()

    @model_validator(mode="after")
    def _evidence_only_when_found(self) -> "EvidenceFindings":
        if self.status is ExplorationStatus.FOUND and not self.evidence:
            raise ValueError("FOUND findings must carry evidence")
        if self.status is not ExplorationStatus.FOUND and self.evidence:
            raise ValueError("Only FOUND findings may carry evidence")
        return self


def usable_evidence(
    request: EvidenceRequest, findings: EvidenceFindings
) -> tuple[CandidateEvidence, ...]:
    """Evidence the graph may hand to the ledger checks.

    Anything outside the request's allowed documents is dropped, and findings
    that exceeded the budget are not trusted. An empty result means the
    criterion keeps its current Unknown or review-needed state.
    """
    if findings.status is not ExplorationStatus.FOUND:
        return ()
    budget = request.budget
    usage = findings.usage
    if (
        usage.steps > budget.max_steps
        or usage.tokens > budget.max_tokens
        or usage.elapsed_seconds > budget.timeout_seconds
    ):
        return ()
    return tuple(
        item
        for item in findings.evidence
        if item.document_ref in request.allowed_documents
    )
