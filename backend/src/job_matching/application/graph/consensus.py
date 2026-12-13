"""Consensus subgraph (WBS 3.5): wires the rules of domain/consensus.py.

    START ─┬▶ tech_lead ─┐
           └▶ hr_agent  ─┴▶ detect ─▶ review ─▶ detect …   (owners re-evaluate)
                                  └─▶ aggregate ─▶ END
                                  └─▶ END                  (system issue)

Each evaluator's output is checked with state.output_issues(); a failing output
is re-requested up to ``output_fix_attempts`` times and then becomes a
SystemIssue("평가 출력") — never an Unknown. After a portfolio supplement the
graph re-enters with ``focus`` set: evaluators re-grade only those criteria and
the round count continues from where it stopped.

The Deep Agent hook belongs in ``review`` for complex conflicts; its call
conditions and budget are undecided, so it is not connected yet.
"""

from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from job_matching.application.contracts import ConflictReview, EvaluationRequest
from job_matching.application.graph.runtime import (
    GraphDeps,
    GraphSettings,
    RetryExhausted,
    call,
)
from job_matching.application.graph.state import ApplicantGraphState
from job_matching.domain import consensus
from job_matching.domain.state import (
    Disagreement,
    Evaluator,
    EvaluatorOutput,
    SystemIssue,
    output_issues,
)

KEYS: dict[Evaluator, Literal["tech_lead", "hr_agent"]] = {
    "Tech Lead": "tech_lead",
    "HR Agent": "hr_agent",
}


def merge(
    previous: EvaluatorOutput | None, new: EvaluatorOutput, focus: list[str]
) -> EvaluatorOutput:
    """Replace only the focused criteria of a previous output with the new one."""
    if previous is None or not focus:
        return new
    keep = set(focus)
    return EvaluatorOutput(
        evaluator=new.evaluator,
        round=new.round,
        evals=[e for e in previous.evals if e.criterion_id not in keep]
        + [e for e in new.evals if e.criterion_id in keep],
        challenges=[c for c in previous.challenges if c.criterion_id not in keep]
        + [c for c in new.challenges if c.criterion_id in keep],
        risks=[*previous.risks, *(r for r in new.risks if r not in previous.risks)],
    )


async def evaluate(
    deps: GraphDeps,
    settings: GraphSettings,
    state: ApplicantGraphState,
    who: Evaluator,
    *,
    round_: int,
    focus: list[str],
    reviews: list[ConflictReview] = (),
) -> tuple[EvaluatorOutput | None, SystemIssue | None]:
    """One evaluator's checked output, or the SystemIssue that replaces it."""
    policy, ledger = state["policy"], state["ledger"]
    previous = state.get(KEYS[who])
    issues: list[str] = []
    for _ in range(settings.output_fix_attempts + 1):
        request = EvaluationRequest(
            evaluator=who,
            application_id=state["application"].id,
            track=state["application"].track,
            posting=state["posting"],
            ledger=ledger,
            owned=sorted(policy.owned_by(who)),
            round=round_,
            focus=focus,
            previous=previous,
            issues=issues,
            reviews=list(reviews),
        )
        try:
            new, _ = await call(
                settings.llm_retry, deps.sleep, deps.evaluators[who].evaluate, request
            )
        except RetryExhausted as e:
            return None, SystemIssue(
                stage="평가 출력",
                detail=f"{who}: 호출 실패 ({e.error_type})",
                retries=e.attempts - 1,
            )
        if new.evaluator != who:
            issues = [f"evaluator 는 {who} 여야 한다"]
            continue
        out = merge(previous, new, focus)
        if not (issues := output_issues(out, ledger, policy)):
            return out, None
    return None, SystemIssue(
        stage="평가 출력",
        detail=f"{who}: 출력 검증 실패 {len(issues)}건",
        retries=settings.output_fix_attempts,
    )


def build_consensus_graph(
    deps: GraphDeps, settings: GraphSettings
) -> CompiledStateGraph:
    def evaluator_node(who: Evaluator):
        async def node(state: ApplicantGraphState) -> dict:
            out, issue = await evaluate(
                deps,
                settings,
                state,
                who,
                round_=state["consensus_round"],
                focus=state.get("focus") or [],
            )
            return {"system_issues": [issue]} if issue else {KEYS[who]: out}

        return node

    def detect(state: ApplicantGraphState) -> dict:
        if state.get("system_issues"):
            return {}
        return {
            "disagreements": consensus.detect(
                state["tech_lead"],
                state["hr_agent"],
                state["policy"],
                state["consensus_round"],
            )
        }

    def targets(state: ApplicantGraphState) -> list[Disagreement]:
        return consensus.to_reevaluate(
            state.get("disagreements", []), state["consensus_round"], state["policy"]
        )

    def route(state: ApplicantGraphState) -> str:
        if state.get("system_issues"):
            return END
        return "review" if targets(state) else "aggregate"

    async def review(state: ApplicantGraphState) -> dict:
        """Screening / Chair notes, then the owners re-grade the disputed criteria."""
        disputed = targets(state)
        reviews: list[ConflictReview] = []
        for d in disputed:
            try:
                note, _ = await call(
                    settings.llm_retry,
                    deps.sleep,
                    deps.reviewer.review,
                    d,
                    state["ledger"],
                )
            except RetryExhausted as e:
                return {
                    "system_issues": [
                        SystemIssue(
                            stage="평가 출력",
                            detail=f"{d.criterion_id}: 충돌 검토 호출 실패 ({e.error_type})",
                            retries=e.attempts - 1,
                        )
                    ]
                }
            reviews.append(note)

        round_ = state["consensus_round"] + 1
        update: dict = {"consensus_round": round_}
        owners = state["policy"].owners
        for who in KEYS:
            mine = [d.criterion_id for d in disputed if owners[d.criterion_id] == who]
            if not mine:
                continue
            out, issue = await evaluate(
                deps,
                settings,
                state,
                who,
                round_=round_,
                focus=mine,
                reviews=[r for r in reviews if r.criterion_id in mine],
            )
            if issue:
                return {"system_issues": [issue]}
            update[KEYS[who]] = out
        return update

    def aggregate(state: ApplicantGraphState) -> dict:
        return {
            "criteria": consensus.aggregate(
                state["tech_lead"],
                state["hr_agent"],
                state["policy"],
                state.get("disagreements", []),
                state["consensus_round"],
            )
        }

    graph = StateGraph(ApplicantGraphState)
    graph.add_node("tech_lead", evaluator_node("Tech Lead"))
    graph.add_node("hr_agent", evaluator_node("HR Agent"))
    graph.add_node("detect", detect)
    graph.add_node("review", review)
    graph.add_node("aggregate", aggregate)
    graph.add_edge(START, "tech_lead")
    graph.add_edge(START, "hr_agent")
    graph.add_edge(["tech_lead", "hr_agent"], "detect")
    graph.add_conditional_edges("detect", route, ["review", "aggregate", END])
    graph.add_edge("review", "detect")
    graph.add_edge("aggregate", END)
    return graph.compile()
