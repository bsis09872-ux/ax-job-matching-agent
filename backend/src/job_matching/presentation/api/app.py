"""FastAPI app for running and reading evaluation batches (WBS 5.1).

The app knows the application layer only: a composition root hands it a
function that opens a ``BatchService`` (graph, checkpointer and collaborators
already assembled) and the Host values it accepts. The lifespan opens the
service once and closes it, cancelling runs still going, on shutdown.

Endpoints: ``/health/live``, ``/health/ready``, ``POST /api/batches`` (202),
``GET /api/batches/{batch_id}``, ``GET /api/batches/{batch_id}/report``,
``POST /api/batches/{batch_id}/resume`` (202, or 200 when already finished).
Swagger UI is at ``/docs``.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Path, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from job_matching.application.use_cases.batch import BatchBusy, BatchError
from job_matching.application.use_cases.batch_report import BatchReport
from job_matching.presentation.api.schemas import (
    BATCH_ID_MAX,
    BATCH_ID_PATTERN,
    BatchAccepted,
    BatchState,
    BatchStatusResponse,
    CheckpointView,
    ErrorBody,
    FieldError,
    Liveness,
    Readiness,
    RunView,
    StartBatchRequest,
)
from job_matching.presentation.api.service import (
    BatchExists,
    BatchNotFound,
    BatchService,
    BatchStatus,
    PoliciesChanged,
)
from job_matching.shared.errors import (
    ConfigurationError,
    PolicyError,
    PromptUnavailable,
)

ServiceOpener = Callable[[], AbstractAsyncContextManager[BatchService]]

# Host header values a loopback bind accepts (DNS rebinding protection).
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")

BatchId = Annotated[
    str, Path(pattern=BATCH_ID_PATTERN, max_length=BATCH_ID_MAX, examples=["b1"])
]

_RESPONSES = {
    404: {"model": ErrorBody, "description": "No such batch"},
    409: {
        "model": ErrorBody,
        "description": "Batch busy, already existing or started under other policies",
    },
}


def _error(code: int, error: str, message: str, **extra) -> JSONResponse:
    body = ErrorBody(error=error, message=message, **extra)
    return JSONResponse(body.model_dump(), status_code=code)


def _install_error_handlers(app: FastAPI) -> None:
    """Fixed messages only: an exception's own text never reaches a response."""

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = sorted(
            {(".".join(map(str, e["loc"])), e["type"]) for e in exc.errors()}
        )
        return _error(
            422,
            "invalid_request",
            "The request does not match the schema",
            fields=[FieldError(field=f, type=t) for f, t in fields],
        )

    @app.exception_handler(BatchNotFound)
    async def not_found(_request: Request, _exc: BatchNotFound) -> JSONResponse:
        return _error(404, "batch_not_found", "No such batch")

    @app.exception_handler(BatchBusy)
    async def busy(_request: Request, _exc: BatchBusy) -> JSONResponse:
        return _error(
            409, "batch_busy", "Another run is using this batch; try again later"
        )

    @app.exception_handler(BatchExists)
    async def exists(_request: Request, _exc: BatchExists) -> JSONResponse:
        return _error(
            409, "batch_exists", "The batch already exists; resume it or use a new ID"
        )

    @app.exception_handler(PoliciesChanged)
    async def changed(_request: Request, _exc: PoliciesChanged) -> JSONResponse:
        return _error(
            409,
            "policies_changed",
            "Policies changed since this batch started; start a new batch",
        )

    @app.exception_handler(BatchError)
    async def conflict(_request: Request, _exc: BatchError) -> JSONResponse:
        return _error(
            409, "batch_conflict", "The batch cannot do this in its current state"
        )

    @app.exception_handler(ConfigurationError)
    @app.exception_handler(PolicyError)
    @app.exception_handler(PromptUnavailable)
    async def unconfigured(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(
            503, "not_configured", "The service is not configured for this operation"
        )

    @app.exception_handler(Exception)
    async def internal(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(500, "internal_error", "Internal error")


def get_service(request: Request) -> BatchService:
    return request.app.state.service


Service = Annotated[BatchService, Depends(get_service)]


def _state(found: BatchStatus) -> BatchState:
    run, snapshot = found.run, found.snapshot
    if run is not None and run.state == "running":
        return "running"
    if snapshot is not None and not snapshot.pending:
        return "finished"
    if run is not None and run.state in ("failed", "cancelled"):
        return "failed"
    return "interrupted"


def _status_body(found: BatchStatus) -> BatchStatusResponse:
    run, snapshot = found.run, found.snapshot
    return BatchStatusResponse(
        batch_id=found.batch_id,
        state=_state(found),
        run=RunView(
            use_case=run.use_case,
            state=run.state,
            started_at=run.started_at,
            finished_at=run.finished_at,
            error_type=run.error_type,
        )
        if run
        else None,
        checkpoint=CheckpointView(
            exists=snapshot is not None,
            pending=list(snapshot.pending) if snapshot else [],
            same_policies=snapshot.same_policies if snapshot else None,
        ),
        report=snapshot.report if snapshot else None,
    )


def _accepted(
    request: Request, response: Response, batch_id: str, state: BatchState
) -> BatchAccepted:
    url = str(request.app.url_path_for("batch_status", batch_id=batch_id))
    response.headers["Location"] = url
    return BatchAccepted(batch_id=batch_id, state=state, status_url=url)


def create_app(
    open_service: ServiceOpener, *, allowed_hosts: Sequence[str] = LOOPBACK_HOSTS
) -> FastAPI:
    """Build the app; nothing is opened until the server runs the lifespan."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_service() as service:
            app.state.service = service
            try:
                yield
            finally:
                await service.aclose()

    app = FastAPI(
        title="AX Job Matching — batch API",
        version="1",
        summary="Start, follow and resume evaluation batches. Local use only.",
        lifespan=lifespan,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))
    _install_error_handlers(app)
    responses = _RESPONSES

    @app.get("/health/live", response_model=Liveness, tags=["health"])
    async def live() -> Liveness:
        return Liveness()

    @app.get(
        "/health/ready",
        response_model=Readiness,
        tags=["health"],
        responses={503: {"model": Readiness, "description": "Not ready"}},
    )
    async def ready(service: Service) -> JSONResponse:
        ok = await service.ready()
        body = Readiness(
            status="ready" if ok else "not_ready",
            checkpointer="ok" if ok else "unavailable",
            synthetic=service.synthetic,
        )
        return JSONResponse(body.model_dump(), status_code=200 if ok else 503)

    @app.post(
        "/api/batches",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=BatchAccepted,
        tags=["batches"],
        responses={409: responses[409]},
    )
    async def start(
        body: StartBatchRequest, service: Service, request: Request, response: Response
    ) -> BatchAccepted:
        """Start evaluating a new batch in the background; poll ``status_url``."""
        batch_id = body.batch_id or datetime.now(UTC).strftime("api-%Y%m%d%H%M%S%f")
        await service.start(batch_id, body.applications)
        return _accepted(request, response, batch_id, "running")

    @app.get(
        "/api/batches/{batch_id}",
        name="batch_status",
        response_model=BatchStatusResponse,
        tags=["batches"],
        responses={404: responses[404]},
    )
    async def batch_status(batch_id: BatchId, service: Service) -> BatchStatusResponse:
        """Run state from this process plus the stored report and pending steps."""
        return _status_body(await service.status(batch_id))

    @app.get(
        "/api/batches/{batch_id}/report",
        response_model=BatchReport,
        tags=["batches"],
        responses={404: responses[404]},
    )
    async def batch_report(batch_id: BatchId, service: Service) -> BatchReport:
        """The stored BatchReport v1 (final once the batch status is finished)."""
        snapshot = await service.snapshot(batch_id)
        if snapshot is None:
            raise BatchNotFound("not found")
        return snapshot.report

    @app.post(
        "/api/batches/{batch_id}/resume",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=BatchAccepted,
        tags=["batches"],
        responses={
            200: {"model": BatchAccepted, "description": "Already finished"},
            **responses,
        },
    )
    async def resume(
        batch_id: BatchId, service: Service, request: Request, response: Response
    ) -> BatchAccepted:
        """Continue a stopped batch from its checkpoint in the background."""
        if await service.resume(batch_id):
            return _accepted(request, response, batch_id, "running")
        response.status_code = status.HTTP_200_OK
        return _accepted(request, response, batch_id, "finished")

    return app
