"""domain/eval_weights.py — 점수 · 범위 계산 (WBS 3.4 · 설계 5판 기준, 2026-12-10).

기준 점수 s = (등급 − 1) ÷ 3 × 100 — 전부 키워드 0점 · 전부 반복 100점 (12-09 결정).
W = 가중치 합, C = 확인된 기준 (등급이 있는 기준) 의 가중치 합 (설계서 06):
  대표 점수 R = Σ(확인) w·s ÷ C   (C = 0 이면 없음)        Coverage = C ÷ W × 100
  최저 가능 = Σ(확인) w·s ÷ W      최고 가능 = 최저 + (W − C) ÷ W × 100
Unknown · 검토 필요 기준은 대표 점수에서 빼고 범위로만 보인다 — 등급을 채워 넣지 않고 경계 계산에만 쓴다.
가중치는 평가 정책 (EvaluationPolicy.weights) 이 준다. 가중치가 없는 트랙은 점수를 내지 않는다.
여기서 정하지 않는 것 (미결): 범위가 겹칠 때의 순위 (boundary_overlap) · 근거 커버리지 하한 · 등급 간격 ·
검토 필요 기준을 범위에 넣는 방식 (지금은 Unknown 과 같이).
파일 · 네트워크 · LLM 을 다루지 않는다.
"""

from job_matching.domain.state import (
    CRITERIA,
    ApplicantState,
    EvaluationResult,
    Score,
    SupplementRecord,
    SystemIssue,
)


def points(grade: int) -> float:
    """기준 점수 0~100."""
    return (grade - 1) / 3 * 100


def score(grades: dict, weights: dict, unresolved=frozenset()) -> Score:
    """기준 → 등급 (None = 확정되지 않음) 을 점수로. unresolved 에 든 기준은 '검토 필요', 나머지 None 은 Unknown."""
    W = sum(weights.values())
    known = {c: w for c, w in weights.items() if grades.get(c) is not None}
    C = sum(known.values())
    ws = sum(w * points(grades[c]) for c, w in known.items())
    open_ = [c for c in weights if grades.get(c) is None]
    return Score(
        value=round(ws / C, 1) if C else None,
        low=round(ws / W, 1),
        high=round(ws / W + (W - C) / W * 100, 1),
        coverage=round(C / W * 100, 1),
        unknown=[c for c in open_ if c not in unresolved],
        unresolved=[c for c in open_ if c in unresolved],
    )


def score_results(results: dict, weights: dict) -> Score:
    """합의 집계 (3.6) 의 기준별 결과 (state.CriterionResult) 로 점수를 낸다 — 3.4 노드가 부르는 곳."""
    return score(
        {c: r.grade for c, r in results.items()},
        weights,
        {c for c, r in results.items() if r.status == "검토 필요"},
    )


def finalize(state: ApplicantState) -> dict:
    """점수 노드 (3.4) 의 본체. 기준별 결과로 점수를 내고, 저장할 평가 결과 (EvaluationResult) 를 조립한다.

    돌려주는 값은 State 에 합쳐질 조각이다: score · result, 새로 생긴 시스템 원인이 있으면 system_issues.
    시스템 원인이 하나라도 있으면 점수를 내지 않는다 — Unknown · 0점으로 바꾸지 않고 순위에서 뺀다.
    """
    app, policy = state["application"], state["policy"]
    criteria = state.get("criteria", {})
    issues = list(state.get("system_issues", []))

    new: list[SystemIssue] = []
    weights = policy.weights.get(app.track)
    if weights is None:
        new.append(SystemIssue(stage="정책", detail=f"{app.track} 가중치가 없다"))
    if not issues and set(criteria) != set(CRITERIA):
        new.append(
            SystemIssue(stage="평가 출력", detail="기준별 결과가 다섯 개가 아니다")
        )

    score_ = None if issues or new else score_results(criteria, weights)

    ledger, hr = state.get("ledger"), state.get("hr_agent")
    result = EvaluationResult(
        application_id=app.id,
        track=app.track,
        criteria=criteria,
        score=score_,
        facts=ledger.facts if ledger else [],
        risks=hr.risks if hr else [],
        supplement=state.get("supplement")
        or SupplementRecord(submitted=app.portfolio_submitted),
        salary=state.get("salary"),
        salary_status=state.get("salary_status", "pending"),
        issues=issues + new,
        policy_version=policy.version,
        rubric_version=policy.rubric_version,
        model_name=state.get("model_name", ""),
        prompt_versions=state.get("prompt_versions", {}),
    )
    out: dict = {"score": score_, "result": result}
    if new:
        out["system_issues"] = new
    return out
