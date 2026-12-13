"""Salary lookup retry information (Salary C안), kept by the application.

The outcome itself is the domain's: ApplicantState.salary_status and
EvaluationResult.salary_status (domain.state.SalaryStatus), with the
reference in EvaluationResult.salary only on success. This model holds what
only the application needs to retry a failed lookup later: how many attempts
were made, the last error type, and the lookup inputs. It never feeds a
score, rank or selection.
"""

from pydantic import BaseModel, ConfigDict, Field


class SalaryRetry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    attempts: int = Field(default=0, ge=0)
    error: str | None = None  # exception type only, never its message
    years: float = Field(ge=0)
    base_pay: int
