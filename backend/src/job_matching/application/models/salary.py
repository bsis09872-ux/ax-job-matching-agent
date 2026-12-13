"""Salary reference lookup state (Salary C안, agreed with 영민 2026-12-13).

TEMPORARY CONTRACT: SalaryLookupStatus moves to the domain, and 영민 adds
``salary_status`` to ApplicantState and EvaluationResult (success ⇔ salary is
set). When that lands, import SalaryLookupStatus from domain/state.py, set
``salary_status`` in the graph, and reduce ``salary_status_of`` to reading the
field. ``pending`` exists only while a run is in progress; final results carry
success, not_applicable or failed. Lookup failure is never a SystemIssue.

The reference itself stays where the domain keeps it: EvaluationResult.salary
(a SalaryCheck). This module records only how the lookup went, per applicant,
so the graph and the card can tell "not attempted" from "failed, retry
pending" and so the lookup can be retried on its own. Nothing here feeds a
score, rank or selection.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class SalaryLookupStatus(StrEnum):
    PENDING = "pending"  # not looked up yet (the applicant stopped earlier)
    SUCCESS = "success"  # the reference answered; see EvaluationResult.salary
    NOT_APPLICABLE = "not_applicable"  # no usable base pay or years: not attempted
    FAILED = "failed"  # system failure after the allowed retries


def salary_status_of(result) -> SalaryLookupStatus | None:
    """The salary status a card shows (TEMPORARY until EvaluationResult has it).

    Before the domain field exists only success is visible from the result;
    not_applicable and failed both read as None ("no reference").
    """
    status = getattr(result, "salary_status", None)
    if status is not None:
        return SalaryLookupStatus(status)
    return SalaryLookupStatus.SUCCESS if result.salary is not None else None


class SalaryLookupState(BaseModel):
    """Application side of a lookup: retry count, error type and retry inputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: SalaryLookupStatus = SalaryLookupStatus.PENDING
    attempts: int = Field(default=0, ge=0)
    error: str | None = None  # exception type only, never its message
    # Lookup inputs, kept so a failed lookup can be retried without re-extraction.
    years: float | None = Field(default=None, ge=0)
    base_pay: int | None = None

    @property
    def retryable(self) -> bool:
        return (
            self.status is SalaryLookupStatus.FAILED
            and self.years is not None
            and self.base_pay is not None
        )
