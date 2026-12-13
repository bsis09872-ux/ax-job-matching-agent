"""A JSON-ready view of one batch run, for the CLI and the web screens.

It only projects what the batch State already holds: no score, rank or
selection is computed here. Salary appears as level and status only — band
amounts and the overshoot stay off screens, as on the card (Notion Card Design §1).
The card body is the shared renderer's Markdown, so the screen and Notion show
the same text.
"""

from typing import Literal

from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ConfigDict

from job_matching.application.card import render_card
from job_matching.application.graph.batch import build_card, latest_results
from job_matching.application.use_cases.batch import batch_thread_id
from job_matching.application.use_cases.policies import PolicyBundle
from job_matching.domain.ranking import SCOPE_ORDER
from job_matching.domain.state import (
    EvaluationResult,
    Level,
    RankEntry,
    SalaryStatus,
    Scope,
    Score,
    Stage,
    Track,
)

REPORT_VERSION = "1"

# selected     — in a selection result
# not_selected — ranked, outside the selection
# excluded     — left out of ranking (system issue or no representative score): a person reviews it
ApplicantStatus = Literal["selected", "not_selected", "excluded"]
# Portfolio supplement as the card shows it: whether it ran, not what it changed
SupplementState = Literal["ran", "not_run", "failed"]


class _View(BaseModel):
    model_config = ConfigDict(frozen=True)


class IssueView(_View):
    stage: Stage
    detail: str
    retries: int


class ApplicantView(_View):
    application_id: str
    name: str
    track: Track
    portfolio_submitted: bool
    status: ApplicantStatus
    rank: RankEntry | None = None
    score: Score | None = None
    salary_status: SalaryStatus | None = None
    salary_level: Level | None = None
    supplement: SupplementState | None = None
    risks: int = 0
    questions: int = 0
    card_url: str | None = None
    card_markdown: str | None = None  # selected applicants only
    issues: list[IssueView] = []


class SelectionView(_View):
    scope: Scope
    n: int
    target: int
    selected: int
    tie_added: int
    excluded: int


class BatchCounts(_View):
    applications: int
    evaluated: int
    rankable: int
    selected: int
    excluded: int


class BatchReport(_View):
    report_version: str = REPORT_VERSION
    # True: demo collaborators and synthetic applicants, not an evaluation.
    synthetic: bool
    batch_id: str
    posting_id: str
    posting_version: str
    policy_versions: dict[str, str]
    selection_policy_version: str
    results_version: str | None
    counts: BatchCounts
    selections: list[SelectionView]
    applicants: list[ApplicantView]
    batch_issues: list[IssueView]


def _issues(items) -> list[IssueView]:
    return [IssueView(stage=i.stage, detail=i.detail, retries=i.retries) for i in items]


def _status(app_id: str, selected: set[str], ranked: set[str]) -> ApplicantStatus:
    if app_id in selected:
        return "selected"
    return "not_selected" if app_id in ranked else "excluded"


def _supplement(result: EvaluationResult) -> SupplementState:
    sup = result.supplement
    return "failed" if sup.failed else "ran" if sup.ran else "not_run"


def _order(view: ApplicantView) -> tuple:
    rank = view.rank
    return (
        rank is None,
        SCOPE_ORDER.index(rank.scope) if rank else 0,
        rank.rank if rank else 0,
        view.application_id,
    )


def build_batch_report(state: dict, *, synthetic: bool) -> BatchReport:
    """Project a finished (or interrupted) batch State into the report."""
    results: dict[str, EvaluationResult] = {
        r.application_id: r for r in latest_results(state.get("results", []))
    }
    ranks: dict[str, RankEntry] = {
        e.application_id: e for e in state.get("ranking", [])
    }
    selections = state.get("selections", [])
    selected = {i for s in selections for i in s.selected}
    cards = state.get("cards", {})
    questions = state.get("questions", {})
    applicants = []
    for app in state.get("applications", []):
        result = results.get(app.id)
        is_selected = app.id in selected and result is not None
        applicants.append(
            ApplicantView(
                application_id=app.id,
                name=app.name,
                track=app.track,
                portfolio_submitted=app.portfolio_submitted,
                status=_status(app.id, selected, set(ranks)),
                rank=ranks.get(app.id),
                score=result.score if result else None,
                salary_status=result.salary_status if result else None,
                salary_level=result.salary.level if result and result.salary else None,
                supplement=_supplement(result) if result else None,
                risks=len(result.risks) if result else 0,
                questions=len(questions.get(app.id, [])),
                card_url=cards.get(app.id),
                card_markdown=render_card(build_card(state, app.id))
                if is_selected and app.id in ranks
                else None,
                issues=_issues(result.issues) if result else [],
            )
        )
    applicants.sort(key=_order)
    return BatchReport(
        synthetic=synthetic,
        batch_id=state["batch_id"],
        posting_id=state["posting"].id,
        posting_version=state["posting"].version,
        policy_versions=dict(state.get("policy_versions", {})),
        selection_policy_version=state["selection_policy"].version,
        results_version=state.get("results_version"),
        counts=BatchCounts(
            applications=len(state.get("applications", [])),
            evaluated=len(results),
            rankable=sum(r.rankable for r in results.values()),
            selected=len(selected),
            excluded=sum(v.status == "excluded" for v in applicants),
        ),
        selections=[
            SelectionView(
                scope=s.scope,
                n=s.n,
                target=s.target,
                selected=len(s.selected),
                tie_added=s.tie_added,
                excluded=len(s.excluded),
            )
            for s in selections
        ],
        applicants=applicants,
        batch_issues=_issues(state.get("system_issues", [])),
    )


async def report_batch(
    graph: CompiledStateGraph, bundle: PolicyBundle, batch_id: str, *, synthetic: bool
) -> BatchReport | None:
    """The report of a stored batch thread, or None if the thread does not exist."""
    thread_id = batch_thread_id(bundle.posting.id, batch_id)
    snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    if not snapshot.values:
        return None
    return build_batch_report(snapshot.values, synthetic=synthetic)
