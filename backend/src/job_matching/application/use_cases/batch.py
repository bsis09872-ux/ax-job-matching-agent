"""Start, resume and maintain a batch run on a checkpointed batch graph.

thread_id rules (proposal, architecture guide §3):
- One batch run is one thread: ``batch:{posting_id}:{batch_id}``. Applicant
  subgraphs are stored inside it under their own checkpoint namespaces.
- Resume with the same thread and no input; finished applicants, questions and
  cards are not redone.
- A thread that already has a checkpoint cannot be started again: a fresh run
  takes a new batch_id, so different inputs never share a thread.
- A batch keeps one policy version: resuming under different policy content is
  refused.
- Maintenance steps (publishing retry, salary refresh) write to the same thread
  and never re-evaluate, re-score, re-rank or re-select.
- One use case at a time per thread: a second call on a busy thread is refused
  with BatchBusy instead of interleaving checkpoint writes. The guard is per
  process; running several worker processes needs a database lock (follow-up).
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from functools import wraps
from inspect import signature
from typing import Any

from langgraph.graph.state import CompiledStateGraph

from job_matching.application.graph.batch import latest_results
from job_matching.application.graph.runtime import Retry, RetryExhausted, call
from job_matching.application.models.salary import SalaryRetry
from job_matching.application.ports import SalaryReference
from job_matching.application.tracing import (
    NO_TRACING,
    RunTracer,
    TraceRun,
    UseCase,
    with_tracing,
)
from job_matching.application.use_cases.policies import PolicyBundle
from job_matching.domain.state import (
    Application,
    EvaluationResult,
    SalaryStatus,
)
from job_matching.shared.errors import JobMatchingError

_ID = re.compile(r"[A-Za-z0-9._-]+")


class BatchError(JobMatchingError):
    """The batch thread cannot be started or resumed as asked."""


class BatchBusy(BatchError):
    """Another use case is running on this batch thread; try again when it ends."""


_running: set[str] = set()


def _exclusive[**P, T](
    fn: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]:
    """Run the use case only if no other one holds the same batch thread.

    The check and the claim have no await between them, so on one event loop
    they cannot interleave.
    """

    params = signature(fn)

    @wraps(fn)
    async def guarded(*args: P.args, **kwargs: P.kwargs) -> T:
        bound = params.bind(*args, **kwargs).arguments
        bundle, batch_id = bound["bundle"], bound["batch_id"]
        thread_id = batch_thread_id(bundle.posting.id, batch_id)
        if thread_id in _running:
            raise BatchBusy(f"{thread_id} is busy with another run")
        _running.add(thread_id)
        try:
            return await fn(*args, **kwargs)
        finally:
            _running.discard(thread_id)

    return guarded


def batch_thread_id(posting_id: str, batch_id: str) -> str:
    for value in (posting_id, batch_id):
        if not _ID.fullmatch(value):
            raise BatchError(
                "Posting and batch IDs may use letters, digits, . _ - only"
            )
    return f"batch:{posting_id}:{batch_id}"


def _config(thread_id: str, max_concurrency: int | None) -> dict[str, Any]:
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if max_concurrency is not None:
        config["max_concurrency"] = max_concurrency
    return config


async def _invoke(
    graph: CompiledStateGraph,
    payload: dict | None,
    config: dict[str, Any],
    bundle: PolicyBundle,
    batch_id: str,
    use_case: UseCase,
    tracer: RunTracer,
) -> dict:
    """Run the graph once with the tracer's config keys, then flush the tracer."""
    run = TraceRun(
        use_case=use_case,
        posting_id=bundle.posting.id,
        batch_id=batch_id,
        thread_id=config["configurable"]["thread_id"],
    )
    try:
        return await graph.ainvoke(
            payload, with_tracing(config, tracer.run_config(run))
        )
    finally:
        await asyncio.to_thread(tracer.flush)


@_exclusive
async def start_batch(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    applications: list[Application],
    *,
    max_concurrency: int | None = None,
    tracer: RunTracer = NO_TRACING,
) -> dict:
    thread_id = batch_thread_id(bundle.posting.id, batch_id)
    config = _config(thread_id, max_concurrency)
    if (await graph.aget_state(config)).values:
        raise BatchError(f"{thread_id} already exists; resume it or use a new batch_id")
    return await _invoke(
        graph,
        {
            "batch_id": batch_id,
            "posting": bundle.posting,
            "policy": bundle.evaluation,
            "selection_policy": bundle.selection,
            "applications": applications,
            "policy_versions": dict(bundle.versions),
        },
        config,
        bundle,
        batch_id,
        "start_batch",
        tracer,
    )


async def _existing(graph: CompiledStateGraph, config: dict, bundle: PolicyBundle):
    snapshot = await graph.aget_state(config)
    if not snapshot.values:
        raise BatchError(f"{config['configurable']['thread_id']} does not exist")
    if snapshot.values.get("policy_versions") != bundle.versions:
        raise BatchError("Policies changed since this batch started; start a new batch")
    return snapshot


@_exclusive
async def resume_batch(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    *,
    max_concurrency: int | None = None,
    tracer: RunTracer = NO_TRACING,
) -> dict:
    """Continue an interrupted run. A finished run is returned unchanged."""
    config = _config(batch_thread_id(bundle.posting.id, batch_id), max_concurrency)
    snapshot = await _existing(graph, config, bundle)
    if not snapshot.next:
        return snapshot.values
    return await _invoke(graph, None, config, bundle, batch_id, "resume_batch", tracer)


@_exclusive
async def retry_publishing(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    *,
    tracer: RunTracer = NO_TRACING,
) -> dict:
    """Redo what failed after ranking: missing question sets, then cards.

    Re-enters the graph right after ``select``: questions are written only for
    selected applicants that have none (a failed 질문 생성), then every selected
    card goes to the publishing service, which leaves up-to-date cards
    unchanged and updates the ones whose content changed (new questions).
    Nothing is re-evaluated, re-ranked or re-selected.
    """
    config = _config(batch_thread_id(bundle.posting.id, batch_id), None)
    snapshot = await _existing(graph, config, bundle)
    if snapshot.next:
        raise BatchError("The batch is still running; resume it first")
    await graph.aupdate_state(config, {}, as_node="select")
    return await _invoke(
        graph, None, config, bundle, batch_id, "retry_publishing", tracer
    )


@_exclusive
async def refresh_salary(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    *,
    salary: SalaryReference,
    retry: Retry,
    sleep=asyncio.sleep,
    tracer: RunTracer = NO_TRACING,
) -> dict[str, SalaryStatus]:
    """Retry failed salary lookups only (Salary C안).

    The stored results are append-only: a success adds a new entry for that
    applicant equal to the latest one except ``salary`` and ``salary_status``
    (validated by the domain model). Earlier entries, scores, ranking,
    selection, results_version and policy versions stay as they are.

    The checkpoint is written first; cards follow from it through the graph's
    own publishing step (HR entries kept, cards whose body did not change are
    left alone). A crash or a Notion failure after the write therefore
    loses no lookup: ``resume_batch`` or ``retry_publishing`` publishes from
    the saved state, and a card never shows a reference the state lacks.
    Returns the new status of each retried applicant.
    """
    config = _config(batch_thread_id(bundle.posting.id, batch_id), None)
    snapshot = await _existing(graph, config, bundle)
    if snapshot.next:
        raise BatchError("The batch is still running; resume it first")
    state = snapshot.values
    results = {r.application_id: r for r in latest_results(state.get("results", []))}
    retries: dict[str, SalaryRetry] = state.get("salary_retries", {})

    changed: dict[str, SalaryStatus] = {}
    attempts_update: dict[str, SalaryRetry] = {}
    refreshed: list[EvaluationResult] = []
    for app_id, result in sorted(results.items()):
        info = retries.get(app_id)
        if result.salary_status != "failed" or info is None:
            continue
        try:
            check, attempts = await call(
                retry, sleep, salary.salary_band, info.years, info.base_pay
            )
        except RetryExhausted as e:
            changed[app_id] = "failed"
            attempts_update[app_id] = info.model_copy(
                update={"attempts": info.attempts + e.attempts, "error": e.error_type}
            )
            continue
        changed[app_id] = "success"
        attempts_update[app_id] = info.model_copy(
            update={"attempts": info.attempts + attempts, "error": None}
        )
        refreshed.append(
            EvaluationResult.model_validate(
                result.model_dump()
                | {"salary": check.model_dump(), "salary_status": "success"}
            )
        )

    if not changed:
        return changed
    update: dict[str, Any] = {"salary_retries": attempts_update}
    if not refreshed:
        # as_node="reconcile": the write follows the graph's last step, so nothing re-runs.
        await graph.aupdate_state(config, update, as_node="reconcile")
        return changed
    update["results"] = refreshed
    # as_node="questions": the next step is dispatch_cards, so the saved state is
    # published by the graph; until then the thread shows that step as pending.
    await graph.aupdate_state(config, update, as_node="questions")
    await _invoke(graph, None, config, bundle, batch_id, "refresh_salary", tracer)
    return changed
