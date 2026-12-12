"""domain/selection.py — Dynamic Selection (WBS 8.2).

배치 순위 (RankEntry) 와 선별 정책 (SelectionPolicy) 으로 인사팀에 넘길 지원자를 고르고,
그 계산을 감사 기록 (SelectionResult) 으로 남긴다. 선별은 합불 판정이 아니다.
파일 · 네트워크 · LLM 을 다루지 않는다. 평가 결과를 고치지 않으므로, 선별 설정만 바꿔 다시 불러도
LLM 평가 · 합의 · 보충은 다시 돌지 않는다.

통합 설계서 03: 목표 인원은 SelectionPolicy.target(n) (ratio · count · hiring_multiplier).
경계 동점자는 모드와 관계없이 전원 포함하므로 실제 전달 인원이 목표를 넘을 수 있다.
가능 점수 범위 중첩은 동점과 구분하며 처리 규칙은 미확정이다.
"""

from job_matching.domain.ranking import SCOPE_ORDER, rankable_results, scope_of
from job_matching.domain.state import (
    EvaluationResult,
    RankEntry,
    SelectionPolicy,
    SelectionResult,
)


def select_scope(entries: list[RankEntry], target: int) -> list[str]:
    """한 순위 범위에서 목표 인원만큼 고른다. 목표 인원째와 순위가 같은 사람은 모두 넣는다."""
    ordered = sorted(entries, key=lambda e: (e.rank, e.application_id))

    if target <= 0:
        return []

    cutoff = ordered[target - 1].rank
    return [e.application_id for e in ordered if e.rank <= cutoff]


def select_batch(
    ranking: list[RankEntry],
    results: list[EvaluationResult],
    policy: SelectionPolicy,
    *,
    batch_id: str,
    results_version: str,
    requested_by: str | None = None,
) -> list[SelectionResult]:
    """배치 선별. 지원자가 있는 순위 범위마다 선별 결과와 감사 기록을 하나씩 낸다."""

    _, outside = rankable_results(results)

    selections: list[SelectionResult] = []
    for scope in SCOPE_ORDER:
        entries = [e for e in ranking if e.scope == scope]
        excluded = sorted(
            r.application_id
            for r in outside
            if scope_of(r, policy.ranking_scope) == scope
        )
        if not entries and not excluded:
            continue

        n = len(entries)
        target = policy.target(n)
        selected = select_scope(entries, target)
        selections.append(
            SelectionResult(
                batch_id=batch_id,
                scope=scope,
                policy=policy,
                results_version=results_version,
                n=n,
                target=target,
                selected=selected,
                tie_added=len(selected) - target,
                excluded=excluded,
                requested_by=requested_by,
            )
        )
    return selections
