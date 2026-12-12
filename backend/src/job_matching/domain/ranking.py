"""domain/ranking.py — Python Batch Ranker (WBS 8.1).

저장된 평가 결과 (EvaluationResult) 를 순위 범위마다 대표 점수로 줄 세운다.
순위에 들지 못한 지원자 (시스템 원인 · 대표 점수 없음) 는 버리지 않고 따로 돌려준다 → 사람 검토.
파일 · 네트워크 · LLM 을 다루지 않는다. 같은 입력이면 입력 순서와 관계없이 같은 결과가 나온다.

통합 설계서 03 · 06: 순위는 배치 완료 후 Python 에서 계산한다. 시스템 오류는 Unknown 또는 0점으로
바꾸지 않고, 정상 복구 전에는 순위 확정에 넣지 않는다. 가능 점수 범위가 겹칠 때의 처리는 미결
(boundary_overlap: pending) 이라 범위만 함께 싣는다.
"""

from job_matching.domain.state import EvaluationResult, RankEntry, Scope

SCOPE_ORDER: list[Scope] = ["신입", "경력", "전체"]


def scope_of(result: EvaluationResult, ranking_scope: str) -> Scope:
    """이 결과가 속한 순위 범위. per_track 이면 지원자의 트랙, all 이면 "전체"."""
    return result.track if ranking_scope == "per_track" else "전체"


def rankable_results(
    results: list[EvaluationResult],
) -> tuple[list[EvaluationResult], list[EvaluationResult]]:
    """순위에 드는 결과와 빠지는 결과로 나눈다. 빠지는 쪽은 사람 검토로 간다."""
    inside = [r for r in results if r.rankable]
    outside = [r for r in results if not r.rankable]
    return inside, outside


def rank_batch(
    results: list[EvaluationResult], ranking_scope: str = "per_track"
) -> list[RankEntry]:
    """배치 순위. 범위마다 대표 점수가 높은 순으로, 같은 점수는 같은 순위 (1, 2, 2, 4)."""
    inside, _ = rankable_results(results)

    ranking: list[RankEntry] = []
    for scope in SCOPE_ORDER:
        group = [r for r in inside if scope_of(r, ranking_scope) == scope]
        group.sort(key=lambda r: (-r.score.value, r.application_id))

        rank = 0
        previous: float | None = None
        for position, r in enumerate(group, start=1):
            if r.score.value != previous:
                rank, previous = position, r.score.value
            ranking.append(
                RankEntry(
                    application_id=r.application_id,
                    scope=scope,
                    rank=rank,
                    value=r.score.value,
                    low=r.score.low,
                    high=r.score.high,
                )
            )
    return ranking
