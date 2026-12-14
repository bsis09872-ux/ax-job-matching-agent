"""FastAPI app for running and reading evaluation batches (WBS 5.1).

The app knows the application layer only: a composition root hands it a
function that opens a ``BatchService`` (graph, checkpointer and collaborators
already assembled) and the Host values it accepts. The lifespan opens the
service once and closes it, cancelling runs still going, on shutdown.

Endpoints: ``/health/live``, ``/health/ready``, ``POST /api/batches`` (202),
``GET /api/batches/{batch_id}``, ``GET /api/batches/{batch_id}/report``,
``POST /api/batches/{batch_id}/resume`` (202, or 200 when already finished).
Swagger UI is at ``/docs``.

Local-only guards, outermost first (guides/api-serving-guide.md):

- every unexpected exception ends here as a fixed 500 body; the log gets the
  method and the exception type name, never its message or traceback;
- the Host header must be one of the allowed hosts, compared exactly
  (DNS rebinding protection);
- a request that changes state (POST, PUT, PATCH, DELETE) carrying an Origin
  header is refused unless that Origin is exactly one of the server's own
  origins; ``null`` is always refused. Clients that send no Origin (curl,
  scripts, the CLI) work as before.
"""

import logging
import re
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Path, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
    BatchNotStarted,
    BatchService,
    BatchStatus,
    PoliciesChanged,
    ServerBusy,
)
from job_matching.shared.errors import (
    ConfigurationError,
    PolicyError,
    PromptUnavailable,
)

logger = logging.getLogger(__name__)

ServiceOpener = Callable[[], AbstractAsyncContextManager[BatchService]]

# Host header values a loopback bind accepts (DNS rebinding protection). An IPv6
# literal is written as it appears in a Host header: in brackets.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")

# Methods that never change state; every other one is checked for its Origin.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# host[:port]; host is a bracketed IPv6 literal or a name / IPv4 address.
_HOST_HEADER = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]{1,5})?")

BatchId = Annotated[
    str, Path(pattern=BATCH_ID_PATTERN, max_length=BATCH_ID_MAX, examples=["b1"])
]

_RESPONSES = {
    403: {"model": ErrorBody, "description": "Origin is not this server's own"},
    404: {"model": ErrorBody, "description": "No such batch"},
    409: {
        "model": ErrorBody,
        "description": "Batch or server busy, batch existing, not started "
        "or started under other policies",
    },
}


def _error(
    code: int, error: str, message: str, *, headers=None, **extra
) -> JSONResponse:
    body = ErrorBody(error=error, message=message, **extra)
    return JSONResponse(body.model_dump(), status_code=code, headers=headers)


def local_origins(hosts: Iterable[str], port: int) -> list[str]:
    """The exact Origin values a browser sends for pages this server serves.

    ``hosts`` are Host header values as the app accepts them (IPv6 in
    brackets). Port 80 is also listed without the port, as browsers omit it.
    """
    origins = []
    for host in hosts:
        origins.append(f"http://{host}:{port}")
        if port == 80:
            origins.append(f"http://{host}")
    return list(dict.fromkeys(o.lower() for o in origins))


class _ContainErrors:
    """Turn any unexpected exception into the fixed 500 body.

    Starlette's own handler for ``Exception`` re-raises after responding, so the
    server would log the message and traceback; this layer never lets one out.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked)
        except Exception as error:  # noqa: BLE001 - logged as a type name only
            logger.error(
                "request failed: %s (%s)", scope["method"], type(error).__name__
            )
            if not started:
                await _error(500, "internal_error", "Internal error")(
                    scope, receive, send
                )


class _LocalOnly:
    """Exact Host allowlist, and exact Origin match for state-changing requests."""

    def __init__(
        self, app: ASGIApp, *, hosts: Sequence[str], origins: Sequence[str]
    ) -> None:
        self.app = app
        self.hosts = frozenset(h.lower() for h in hosts)
        self.origins = frozenset(o.lower() for o in origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if not self._host_allowed(headers.getlist("host")):
            await _error(400, "invalid_host", "Host header not allowed")(
                scope, receive, send
            )
            return
        if scope["method"] not in _SAFE_METHODS and not self._origin_allowed(
            headers.getlist("origin")
        ):
            await _error(403, "origin_not_allowed", "Cross-origin request refused")(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)

    def _host_allowed(self, values: list[str]) -> bool:
        if len(values) != 1:
            return False
        match = _HOST_HEADER.fullmatch(values[0])
        return match is not None and match.group(1).lower() in self.hosts

    def _origin_allowed(self, values: list[str]) -> bool:
        if not values:
            return True  # not a browser request: curl, scripts, the CLI
        if len(values) != 1:
            return False
        return values[0].lower() in self.origins  # "null" is never listed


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

    @app.exception_handler(BatchNotStarted)
    async def not_started(_request: Request, _exc: BatchNotStarted) -> JSONResponse:
        return _error(
            409,
            "batch_not_started",
            "Nothing was saved for this batch; start it again with the same ID",
        )

    @app.exception_handler(ServerBusy)
    async def server_busy(_request: Request, _exc: ServerBusy) -> JSONResponse:
        return _error(
            409, "server_busy", "Another batch is running; try again when it ends"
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

    @app.exception_handler(StarletteHTTPException)
    async def http_error(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        # Fixed text per status; exc.detail is not echoed.
        error, message = _HTTP_ERRORS.get(
            exc.status_code, ("http_error", "The request failed")
        )
        return _error(exc.status_code, error, message, headers=exc.headers)

    # Everything else is turned into a 500 by _ContainErrors, outside the router.


_HTTP_ERRORS = {
    400: ("bad_request", "The request could not be read"),
    404: ("not_found", "No such resource"),
    405: ("method_not_allowed", "Method not allowed for this resource"),
}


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
    open_service: ServiceOpener,
    *,
    allowed_hosts: Sequence[str] = LOOPBACK_HOSTS,
    allowed_origins: Sequence[str] = (),
) -> FastAPI:
    """Build the app; nothing is opened until the server runs the lifespan.

    ``allowed_origins`` are the server's own origins (``local_origins``): a
    state-changing request with any other Origin header is refused.
    """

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
    # The last one added is the outermost: _ContainErrors wraps everything.
    app.add_middleware(_LocalOnly, hosts=allowed_hosts, origins=allowed_origins)
    app.add_middleware(_ContainErrors)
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
        responses={403: responses[403], 409: responses[409]},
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
