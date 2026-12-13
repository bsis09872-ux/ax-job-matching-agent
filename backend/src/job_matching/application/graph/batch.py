"""Batch graph: one posting's applications, from fan-out to published cards.

    intake ─(Send per application)─▶ applicant ─▶ rank ─▶ select
           └─(no applications)─────────────────▶ rank
    select ─(Send per selected)─▶ questions ─▶ dispatch_cards ─(Send per card)─▶ publish ─▶ reconcile ─▶ END
           └─(nobody selected)──────────────▶ dispatch_cards ─────────────────────────────▶ reconcile

- Ranking and selection are the deterministic domain functions; the service
  makes no pass/fail decision.
- Each applicant, question set and card is its own task, so after a crash the
  thread resumes without redoing finished work.
- Every selected card goes to the publishing service, which looks the card
  up by batch ID + application ID and decides create / update / unchanged
  from the body hash (card design v3 §6; ``cards`` holds the URLs and means
  "it exists, do not create it again"). ``reconcile`` then turns 현재 선별 off
  on cards of this batch that are no longer selected; their pages are kept.
- Question or card failures are recorded as SystemIssue and do not undo the
  ranking; publishing can be retried on its own (use_cases.batch).
"""

import hashlib
import json

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from job_matching.application.cards.models import (
    CardPublishRequest,
    SelectionSyncRequest,
)
from job_matching.application.cards.publishing import prepare_request
from job_matching.application.graph.applicant import build_applicant_graph
from job_matching.application.graph.consensus import batch_key
from job_matching.application.graph.exploration import ExplorationRecord
from job_matching.application.graph.runtime import (
    GraphDeps,
    GraphSettings,
    RetryExhausted,
    call,
)
from job_matching.application.graph.state import BatchGraphState
from job_matching.domain.ranking import rank_batch
from job_matching.domain.selection import select_batch
from job_matching.domain.state import (
    Application,
    Card,
    EvaluationResult,
    RankEntry,
    SelectionResult,
    SystemIssue,
)


def latest_results(results: list[EvaluationResult]) -> list[EvaluationResult]:
    """One result per applicant: the last one recorded wins (reprocessing, refresh)."""
    by_id = {r.application_id: r for r in results}
    return sorted(by_id.values(), key=lambda r: r.application_id)


# Reference-only fields: they never feed a score, rank or selection.
SALARY_FIELDS = frozenset({"salary", "salary_status"})


def results_version(results: list[EvaluationResult]) -> str:
    """Content hash of the evaluation a ranking and selection were computed from.

    Salary reference fields are left out, so a salary refresh (a new result
    entry with only the reference changed) keeps the same results_version and
    selection; the card body (and so its hash) still changes.
    """
    payload = json.dumps(
        [
            r.model_dump(mode="json", exclude=SALARY_FIELDS & set(type(r).model_fields))
            for r in results
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


def selected_ids(selections: list[SelectionResult]) -> list[str]:
    return sorted({i for s in selections for i in s.selected})


def selection_version(state: BatchGraphState) -> str:
    """The selection policy's version (card design v3 §2, §8)."""
    return state["selection_policy"].version


def build_card(state: BatchGraphState, application_id: str) -> Card:
    apps = {a.id: a for a in state["applications"]}
    results = {r.application_id: r for r in latest_results(state["results"])}
    rank: RankEntry = next(
        e for e in state["ranking"] if e.application_id == application_id
    )
    return Card(
        application=apps[application_id],
        result=results[application_id],
        rank=rank,
        questions=state.get("questions", {}).get(application_id, []),
        batch_id=state["batch_id"],
        selection_version=selection_version(state),
    )


def build_batch_graph(
    deps: GraphDeps, settings: GraphSettings, *, checkpointer=None
) -> CompiledStateGraph:
    applicant_graph = build_applicant_graph(deps, settings)

    def intake(state: BatchGraphState) -> dict:
        ids = [a.id for a in state.get("applications", [])]
        if len(ids) != len(set(ids)):
            raise ValueError("Application IDs must be unique within a batch")
        return {}

    def fan_out(state: BatchGraphState):
        apps: list[Application] = state.get("applications", [])
        if not apps:
            return "rank"
        return [
            Send(
                "applicant",
                {
                    "application": a,
                    "posting": state["posting"],
                    "policy": state["policy"],
                },
            )
            for a in apps
        ]

    async def recorded_explorations(config) -> list[ExplorationRecord]:
        """Exploration records already in this batch's checkpoints.

        Applicants explore only while the applicant step is pending, so the
        records are in the applicant subgraphs of that step: finished ones and
        those that stopped mid-way alike. A resumed batch continues its quota
        from them instead of starting from zero.
        """
        thread_id = batch_key(config)
        if checkpointer is None or thread_id is None:
            return []
        snapshot = await compiled.aget_state(
            {"configurable": {"thread_id": thread_id}}, subgraphs=True
        )
        return list(_explorations_in(snapshot))

    async def applicant(payload: dict, config) -> dict:
        if deps.exploration is not None:
            # Seed this batch's quota once per process, before any applicant explores.
            await deps.exploration.quota(
                batch_key(config), lambda: recorded_explorations(config)
            )
        out = await applicant_graph.ainvoke(payload, config)
        app_id = payload["application"].id
        update: dict = {"results": [out["result"]]}
        if retry := out.get("salary_retry"):
            update["salary_retries"] = {app_id: retry}
        return update

    def rank(state: BatchGraphState) -> dict:
        results = latest_results(state.get("results", []))
        return {
            "results_version": results_version(results),
            "ranking": rank_batch(results, state["selection_policy"].ranking_scope),
        }

    def select(state: BatchGraphState) -> dict:
        return {
            "selections": select_batch(
                state["ranking"],
                latest_results(state.get("results", [])),
                state["selection_policy"],
                batch_id=state["batch_id"],
                results_version=state["results_version"],
            )
        }

    def to_questions(state: BatchGraphState):
        have = state.get("questions", {})
        results = {r.application_id: r for r in latest_results(state["results"])}
        sends = [
            Send("questions", {"result": results[i], "posting": state["posting"]})
            for i in selected_ids(state["selections"])
            if i not in have
        ]
        return sends or "dispatch_cards"

    async def questions(payload: dict) -> dict:
        result = payload["result"]
        try:
            written, _ = await call(
                settings.llm_retry,
                deps.sleep,
                deps.questions.write,
                result,
                payload["posting"],
            )
        except RetryExhausted as e:
            return {
                "system_issues": [
                    SystemIssue(
                        stage="발행",
                        detail=f"{result.application_id}: 예상 질문 생성 실패 ({e.error_type})",
                        retries=e.attempts - 1,
                    )
                ]
            }
        return {"questions": {result.application_id: written}}

    def dispatch_cards(state: BatchGraphState) -> dict:
        return {}

    def to_cards(state: BatchGraphState):
        sends = [
            Send(
                "publish",
                {"request": prepare_request(build_card(state, i))},
            )
            for i in selected_ids(state.get("selections", []))
        ]
        return sends or "reconcile"

    async def publish(payload: dict) -> dict:
        request: CardPublishRequest = payload["request"]
        app_id = request.card.application.id
        try:
            published, _ = await call(
                settings.io_retry, deps.sleep, deps.publisher.publish, request
            )
        except RetryExhausted as e:
            return {
                "system_issues": [
                    SystemIssue(
                        stage="발행",
                        detail=f"{app_id}: 카드 발행 실패 ({e.error_type})",
                        retries=e.attempts - 1,
                    )
                ]
            }
        return {"cards": {app_id: published.page_url}}

    async def reconcile(state: BatchGraphState) -> dict:
        request = SelectionSyncRequest(
            batch_id=state["batch_id"],
            selected=selected_ids(state.get("selections", [])),
        )
        try:
            await call(
                settings.io_retry,
                deps.sleep,
                deps.publisher.reconcile_selection,
                request,
            )
        except RetryExhausted as e:
            return {
                "system_issues": [
                    SystemIssue(
                        stage="발행",
                        detail=f"현재 선별 표시 갱신 실패 ({e.error_type})",
                        retries=e.attempts - 1,
                    )
                ]
            }
        return {}

    graph = StateGraph(BatchGraphState)
    graph.add_node("intake", intake)
    graph.add_node("applicant", applicant)
    graph.add_node("rank", rank)
    graph.add_node("select", select)
    graph.add_node("questions", questions)
    graph.add_node("dispatch_cards", dispatch_cards)
    graph.add_node("publish", publish)
    graph.add_node("reconcile", reconcile)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", fan_out, ["applicant", "rank"])
    graph.add_edge("applicant", "rank")
    graph.add_edge("rank", "select")
    graph.add_conditional_edges("select", to_questions, ["questions", "dispatch_cards"])
    graph.add_edge("questions", "dispatch_cards")
    graph.add_conditional_edges("dispatch_cards", to_cards, ["publish", "reconcile"])
    graph.add_edge("publish", "reconcile")
    graph.add_edge("reconcile", END)
    compiled = graph.compile(checkpointer=checkpointer)
    return compiled


def _explorations_in(snapshot) -> list[ExplorationRecord]:
    """Every ExplorationRecord in a state snapshot and its subgraph snapshots
    (the same record may appear more than once; the quota counts it once)."""
    found = list((snapshot.values or {}).get("explorations", []))
    for task in snapshot.tasks:
        if task.state is not None and not isinstance(task.state, dict):
            found += _explorations_in(task.state)
    return [r for r in found if isinstance(r, ExplorationRecord)]
