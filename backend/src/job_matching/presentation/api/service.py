"""Run batch use cases in the background of one server process and track them.

Execution model (guides/api-serving-guide.md):

- A start or resume request is checked, claimed and handed to an asyncio task
  on the server's event loop; the request returns at once. The task calls the
  existing use case (``start_batch`` / ``resume_batch``) unchanged.
- Status comes from two places: the checkpoint (``inspect_batch``: report and
  pending steps) and this process's in-memory run registry (running, failed,
  cancelled, finished). The checkpoint survives a restart when it is in
  PostgreSQL; the registry never does.
- One run per batch thread at a time. The registry claim happens with no await
  between check and claim, and the use cases keep their own per-thread guard
  (``BatchBusy``). Both are per process: run a single worker only.
- One active batch per server (MVP): a start or resume while another batch runs
  is refused (``ServerBusy``). Applicants inside the running batch are still
  processed in parallel as the graph settings say; the CLI is unaffected.
- Errors kept for a run are the exception type name only, never its message,
  so no document text, personal data or token can reach a response or a log.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from job_matching.application.tracing import NO_TRACING, RunTracer
from job_matching.application.use_cases.batch import (
    BatchBusy,
    BatchError,
    batch_thread_id,
    resume_batch,
    start_batch,
)
from job_matching.application.use_cases.batch_status import (
    BatchSnapshot,
    check_checkpointer,
    inspect_batch,
)
from job_matching.application.use_cases.policies import PolicyBundle
from job_matching.domain.state import Application
from job_matching.shared.errors import JobMatchingError

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

logger = logging.getLogger(__name__)

RunUseCase = Literal["start_batch", "resume_batch"]

# One active batch per server (MVP); applicants inside it still run in parallel.
MAX_ACTIVE_RUNS = 1
RunState = Literal["running", "finished", "failed", "cancelled"]


class BatchNotFound(JobMatchingError):
    """No checkpoint and no run in this process for the batch."""


class BatchExists(BatchError):
    """start on a batch that already has a checkpoint."""


class PoliciesChanged(BatchError):
    """resume under policies other than the ones the batch started with."""


class BatchNotStarted(BatchError):
    """resume of a batch whose run here failed before its first checkpoint."""


class ServerBusy(BatchError):
    """Another batch is running in this server; one at a time (MVP)."""


@dataclass
class RunRecord:
    use_case: RunUseCase
    started_at: datetime
    state: RunState = "running"
    finished_at: datetime | None = None
    error_type: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)


@dataclass(frozen=True)
class BatchStatus:
    batch_id: str
    run: RunRecord | None
    snapshot: BatchSnapshot | None


def _now() -> datetime:
    return datetime.now(UTC)


class BatchService:
    """The use cases the HTTP layer may call, over one assembled graph.

    The graph, policies and tracer come from a composition root
    (``job_matching.serve`` or the demo); this class never builds adapters.
    """

    def __init__(
        self,
        graph: "CompiledStateGraph",
        bundle: PolicyBundle,
        *,
        synthetic: bool,
        tracer: RunTracer = NO_TRACING,
    ) -> None:
        self.graph = graph
        self.bundle = bundle
        self.synthetic = synthetic
        self.tracer = tracer
        self._runs: dict[str, RunRecord] = {}

    def _thread(self, batch_id: str) -> str:
        return batch_thread_id(self.bundle.posting.id, batch_id)

    def _busy(self, thread_id: str) -> bool:
        run = self._runs.get(thread_id)
        return run is not None and run.state == "running"

    def _check_free(self, thread_id: str, seen: RunRecord | None) -> None:
        """Refuse a run on a busy batch, or any run while the server is full.

        ``seen`` is the batch's record when the request checked the checkpoint:
        another one now means a run started (and maybe ended) meanwhile, so that
        check is stale and the request is refused as busy, keeping the record.
        """
        if self._busy(thread_id) or self._runs.get(thread_id) is not seen:
            raise BatchBusy("busy")
        active = sum(1 for r in self._runs.values() if r.state == "running")
        if active >= MAX_ACTIVE_RUNS:
            raise ServerBusy("server busy")

    async def snapshot(self, batch_id: str) -> BatchSnapshot | None:
        return await inspect_batch(
            self.graph, self.bundle, batch_id, synthetic=self.synthetic
        )

    async def start(self, batch_id: str, applications: list[Application]) -> None:
        """Claim the batch and start evaluating it in the background."""
        thread_id = self._thread(batch_id)
        if self._busy(thread_id):
            raise BatchBusy("busy")
        seen = self._runs.get(thread_id)
        if await self.snapshot(batch_id) is not None:
            raise BatchExists("exists")
        self._launch(
            thread_id,
            seen,
            "start_batch",
            lambda: start_batch(
                self.graph, self.bundle, batch_id, applications, tracer=self.tracer
            ),
        )

    async def resume(self, batch_id: str) -> bool:
        """Continue a stopped batch in the background.

        Returns False, starting nothing, when the stored run already finished.
        """
        thread_id = self._thread(batch_id)
        if self._busy(thread_id):
            raise BatchBusy("busy")
        seen = self._runs.get(thread_id)
        snapshot = await self.snapshot(batch_id)
        if snapshot is None:
            if thread_id in self._runs:  # failed before its first checkpoint
                raise BatchNotStarted("not started")
            raise BatchNotFound("not found")
        if not snapshot.same_policies:
            raise PoliciesChanged("policies changed")
        if not snapshot.pending:
            return False
        self._launch(
            thread_id,
            seen,
            "resume_batch",
            lambda: resume_batch(self.graph, self.bundle, batch_id, tracer=self.tracer),
        )
        return True

    def _launch(
        self,
        thread_id: str,
        seen: RunRecord | None,
        use_case: RunUseCase,
        run: Callable[[], Awaitable[object]],
    ) -> None:
        # Checked again after the awaits above, now with the server-wide limit
        # (so a finished or missing batch still answers as such); no await from
        # here to the claim.
        self._check_free(thread_id, seen)
        record = RunRecord(use_case=use_case, started_at=_now())
        self._runs[thread_id] = record
        record.task = asyncio.get_running_loop().create_task(
            self._track(thread_id, record, run)
        )

    async def _track(
        self, thread_id: str, record: RunRecord, run: Callable[[], Awaitable[object]]
    ) -> None:
        try:
            await run()
            record.state = "finished"
        except asyncio.CancelledError:
            record.state = "cancelled"
            raise
        except (KeyboardInterrupt, SystemExit):
            record.state = "failed"
            record.error_type = "Interrupted"
            raise
        except BaseException as error:  # noqa: BLE001 - kept as a type name only
            record.state = "failed"
            record.error_type = type(error).__name__
            logger.warning(
                "batch run failed: %s %s (%s)",
                thread_id,
                record.use_case,
                record.error_type,
            )
        finally:
            record.finished_at = _now()

    async def status(self, batch_id: str) -> BatchStatus:
        thread_id = self._thread(batch_id)
        run = self._runs.get(thread_id)
        before = run.state if run else None
        snapshot = await self.snapshot(batch_id)
        if run is not self._runs.get(thread_id) or (run and run.state != before):
            # A run started or ended during the read; its checkpoint is written
            # before its record changes, so a second read is current.
            run = self._runs.get(thread_id)
            snapshot = await self.snapshot(batch_id)
        if run is None and snapshot is None:
            raise BatchNotFound("not found")
        return BatchStatus(batch_id=batch_id, run=run, snapshot=snapshot)

    async def ready(self) -> bool:
        try:
            await check_checkpointer(self.graph)
        except Exception as error:  # noqa: BLE001 - reported as not ready
            logger.warning("checkpointer not ready (%s)", type(error).__name__)
            return False
        return True

    async def aclose(self) -> None:
        """Cancel runs still going; their finished steps stay in the checkpoint."""
        tasks = [
            r.task
            for r in self._runs.values()
            if r.task is not None and not r.task.done()
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
