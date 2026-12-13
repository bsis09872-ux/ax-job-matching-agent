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
"""

import asyncio
import re
from typing import Any

from langgraph.graph.state import CompiledStateGraph

from job_matching.application.cards.publishing import prepare_request
from job_matching.application.contracts import CardPublisher, CardRenderer
from job_matching.application.graph.batch import (
    build_card,
    latest_results,
    selected_ids,
)
from job_matching.application.graph.runtime import Retry, RetryExhausted, call
from job_matching.application.models.salary import (
    SalaryLookupState,
    SalaryLookupStatus,
)
from job_matching.application.ports import SalaryReference
from job_matching.application.use_cases.policies import PolicyBundle
from job_matching.domain.state import Application, EvaluationResult, SystemIssue
from job_matching.shared.errors import JobMatchingError

_ID = re.compile(r"[A-Za-z0-9._-]+")


class BatchError(JobMatchingError):
    """The batch thread cannot be started or resumed as asked."""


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


async def start_batch(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    applications: list[Application],
    *,
    max_concurrency: int | None = None,
) -> dict:
    thread_id = batch_thread_id(bundle.posting.id, batch_id)
    config = _config(thread_id, max_concurrency)
    if (await graph.aget_state(config)).values:
        raise BatchError(f"{thread_id} already exists; resume it or use a new batch_id")
    return await graph.ainvoke(
        {
            "batch_id": batch_id,
            "posting": bundle.posting,
            "policy": bundle.evaluation,
            "selection_policy": bundle.selection,
            "applications": applications,
            "policy_versions": dict(bundle.versions),
        },
        config,
    )


async def _existing(graph: CompiledStateGraph, config: dict, bundle: PolicyBundle):
    snapshot = await graph.aget_state(config)
    if not snapshot.values:
        raise BatchError(f"{config['configurable']['thread_id']} does not exist")
    if snapshot.values.get("policy_versions") != bundle.versions:
        raise BatchError("Policies changed since this batch started; start a new batch")
    return snapshot


async def resume_batch(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    *,
    max_concurrency: int | None = None,
) -> dict:
    """Continue an interrupted run. A finished run is returned unchanged."""
    config = _config(batch_thread_id(bundle.posting.id, batch_id), max_concurrency)
    snapshot = await _existing(graph, config, bundle)
    if not snapshot.next:
        return snapshot.values
    return await graph.ainvoke(None, config)


async def retry_publishing(
    graph: CompiledStateGraph, bundle: PolicyBundle, batch_id: str
) -> dict:
    """Publish cards still missing for selected applicants (e.g. after 발행 issues).

    Re-enters the graph at dispatch_cards; the publishing service leaves cards
    that are already up to date unchanged.
    """
    config = _config(batch_thread_id(bundle.posting.id, batch_id), None)
    snapshot = await _existing(graph, config, bundle)
    if snapshot.next:
        raise BatchError("The batch is still running; resume it first")
    await graph.aupdate_state(config, {}, as_node="questions")
    return await graph.ainvoke(None, config)


async def refresh_salary(
    graph: CompiledStateGraph,
    bundle: PolicyBundle,
    batch_id: str,
    *,
    salary: SalaryReference,
    publisher: CardPublisher,
    renderer: CardRenderer,
    retry: Retry,
    sleep=asyncio.sleep,
) -> dict[str, SalaryLookupState]:
    """Retry failed salary lookups only (Salary C안).

    A success updates EvaluationResult.salary and the lookup state, then the
    automatic part of that applicant's card. Nothing is re-evaluated,
    re-scored, re-ranked or re-selected, and HR entries on cards are kept.
    Returns the lookups that were retried, with their new state.
    """
    config = _config(batch_thread_id(bundle.posting.id, batch_id), None)
    snapshot = await _existing(graph, config, bundle)
    if snapshot.next:
        raise BatchError("The batch is still running; resume it first")
    state = snapshot.values
    results = {r.application_id: r for r in latest_results(state.get("results", []))}

    changed: dict[str, SalaryLookupState] = {}
    refreshed: list[EvaluationResult] = []
    for app_id, lookup in sorted(state.get("salary_lookups", {}).items()):
        if not lookup.retryable or app_id not in results:
            continue
        try:
            check, attempts = await call(
                retry, sleep, salary.salary_band, lookup.years, lookup.base_pay
            )
        except RetryExhausted as e:
            changed[app_id] = lookup.model_copy(
                update={"attempts": lookup.attempts + e.attempts, "error": e.error_type}
            )
            continue
        changed[app_id] = lookup.model_copy(
            update={
                "status": SalaryLookupStatus.SUCCESS,
                "attempts": lookup.attempts + attempts,
                "error": None,
            }
        )
        refreshed.append(results[app_id].model_copy(update={"salary": check}))

    if not changed:
        return changed
    update: dict[str, Any] = {"salary_lookups": changed}
    if refreshed:
        revision = state.get("card_revision", 0) + 1
        merged = {
            **state,
            "results": [*state["results"], *refreshed],
            "salary_lookups": {**state.get("salary_lookups", {}), **changed},
        }
        selected = set(selected_ids(state.get("selections", [])))
        cards: dict[str, str] = {}
        issues: list[SystemIssue] = []
        for result in refreshed:
            app_id = result.application_id
            if app_id not in selected:
                continue
            request = prepare_request(
                build_card(merged, app_id),
                renderer,
                results_version=state["results_version"],
                revision=revision,
            )
            try:
                published, _ = await call(retry, sleep, publisher.publish, request)
            except RetryExhausted as e:
                issues.append(
                    SystemIssue(
                        stage="발행",
                        detail=f"{app_id}: 보상 참고 카드 갱신 실패 ({e.error_type})",
                        retries=e.attempts - 1,
                    )
                )
                continue
            if published.action != "stale":
                cards[app_id] = published.page_url
        update |= {"results": refreshed, "card_revision": revision}
        if cards:
            update["cards"] = cards
        if issues:
            update["system_issues"] = issues
    # as_node="reconcile": the write follows the graph's last step, so nothing re-runs.
    await graph.aupdate_state(config, update, as_node="reconcile")
    return changed
