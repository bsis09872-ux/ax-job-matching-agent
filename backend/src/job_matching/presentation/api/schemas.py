"""Request and response bodies of the batch API.

Applications are the domain ``Application`` model, validated as the CLI
validates its applications file. Results are ``BatchReport`` v1 unchanged.
Error bodies name fields and error types, never the submitted values.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from job_matching.application.use_cases.batch_report import BatchReport
from job_matching.domain.state import Application
from job_matching.presentation.api.service import RunState, RunUseCase

# Same alphabet batch_thread_id accepts; the length cap keeps thread IDs short.
BATCH_ID_PATTERN = r"^[A-Za-z0-9._-]+$"
BATCH_ID_MAX = 100


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartBatchRequest(_Body):
    batch_id: str | None = Field(
        default=None,
        pattern=BATCH_ID_PATTERN,
        max_length=BATCH_ID_MAX,
        description="New batch ID; generated when omitted. A used ID is refused (409).",
    )
    applications: list[Application] = Field(min_length=1)

    @field_validator("applications")
    @classmethod
    def _unique_ids(cls, value: list[Application]) -> list[Application]:
        ids = [a.id for a in value]
        if len(ids) != len(set(ids)):
            raise PydanticCustomError(
                "duplicate_application_id", "application ids must be unique"
            )
        return value


BatchState = Literal["running", "failed", "interrupted", "finished"]


class BatchAccepted(BaseModel):
    batch_id: str
    state: BatchState
    status_url: str


class RunView(BaseModel):
    """This process's record of the last start/resume of the batch."""

    use_case: RunUseCase
    state: RunState
    started_at: datetime
    finished_at: datetime | None = None
    error_type: str | None = None  # exception type name only


class CheckpointView(BaseModel):
    exists: bool
    pending: list[str] = []  # graph steps still to run
    same_policies: bool | None = None


class BatchStatusResponse(BaseModel):
    """running     — a run is going in this process
    failed      — the last run in this process ended with an error; resume it,
                  or, when ``checkpoint.exists`` is false (it failed before
                  anything was saved), start it again with the same ID
    interrupted — the checkpoint stopped part way and nothing runs (e.g. after
                  a restart); resume it
    finished    — the stored run reached its end; ``report`` is final
    """

    batch_id: str
    state: BatchState
    run: RunView | None
    checkpoint: CheckpointView
    report: BatchReport | None


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    checkpointer: Literal["ok", "unavailable"]
    synthetic: bool


class FieldError(BaseModel):
    field: str
    type: str


class ErrorBody(BaseModel):
    error: str
    message: str
    fields: list[FieldError] = []
