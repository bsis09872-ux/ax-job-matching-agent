"""domain/consensus.py — 합의 규칙 (WBS 3.6).

두 평가자의 답안지 (EvaluatorOutput) 에서 이견을 판별하고 (detect), 소유자가 다시 평가할 기준을
고르고 (to_reevaluate), 기준별 결과 (CriterionResult) 로 집계한다 (aggregate).
파일 · 네트워크 · LLM 을 다루지 않는다. 이 함수들을 노드로 감싸 잇는 일은 그래프 (3.5) 가 한다.
답안지는 출력 검증 (state.output_issues) 을 통과한 것이어야 한다.

통합 설계서 02 (역할 분리형 선택적 합의 · A안): 소유자의 등급이 그 기준의 등급이다. 비소유자는
근거를 단 이의만 내고, 이의는 등급을 바꾸지 못한다. 풀리지 않은 충돌은 등급을 비우고 "검토 필요" 로
돌려준다 (임의 점수 확정 금지). 다수결도 평균도 쓰지 않는다.

설계서가 비워 두어 여기서 정한 것 (2026-12-11)
- 이의의 about (사실 · 해석) 을 그대로 믿는다. 근거를 다시 대조하지 않는다 (영민 결정).
- 이의의 제안 등급이 소유자의 등급과 같으면 이견으로 세지 않는다. 이의는 결과에 남긴다 (영민 결정 12-12).
- 진전 없음 = 소유자의 등급과 근거가 앞 회차와 같다. 한도 전이라도 조정을 끝낸다 (영민 결정).
- 정책 충돌 · 시스템 오류는 앞 단계가 넘겨준다 (given). 여기서는 기록에 올려 경로만 붙인다 (영민 결정).
- 회차는 평가 회차다. max_rounds 가 n 이면 소유자의 재평가는 n − 1 번이다.
"""

from collections.abc import Mapping
from typing import Literal

from job_matching.domain.state import (
    CRITERIA,
    Challenge,
    CriterionEval,
    CriterionResult,
    Disagreement,
    EvaluationPolicy,
    EvaluatorOutput,
)

CONFLICTS = ("사실 충돌", "해석 충돌")


def _sides(
    criterion: str,
    tech: EvaluatorOutput,
    hr: EvaluatorOutput,
    policy: EvaluationPolicy,
) -> tuple[CriterionEval, list[Challenge]]:
    """기준 하나의 두 쪽: 소유자가 매긴 줄과, 그 기준에 들어온 이의."""
    owner = tech if policy.owners[criterion] == tech.evaluator else hr
    own = {e.criterion_id: e for e in owner.evals}[criterion]
    challenges = [
        ch
        for out in (tech, hr)
        for ch in out.challenges
        if ch.criterion_id == criterion
    ]
    return own, challenges


def detect(
    tech: EvaluatorOutput,
    hr: EvaluatorOutput,
    policy: EvaluationPolicy,
    round_: int,
    given: Mapping[str, Literal["정책 충돌", "시스템 오류"]] | None = None,
) -> list[Disagreement]:
    """이견 판별 (Disagreement Detector). 이번 회차에 이견이 있는 기준마다 기록 하나를 낸다.

    given 은 앞 단계가 판별해 넘겨준 것이다 (기준 → 정책 충돌 | 시스템 오류). 여기서는 기록에 올려
    경로 (route) 만 붙인다.
    """

    disagreements: list[Disagreement] = []
    for c in CRITERIA:
        own, challenges = _sides(c, tech, hr, policy)

        live = [
            ch
            for ch in challenges
            if ch.proposed_grade is None or ch.proposed_grade != own.grade
        ]

        if given and c in given:
            kind = given[c]
        elif live:
            kind = (
                "사실 충돌" if any(ch.about == "사실" for ch in live) else "해석 충돌"
            )
        elif own.grade is None:
            kind = "정보 부족"
        else:
            continue

        disagreements.append(
            Disagreement(
                round=round_,
                criterion_id=c,
                kind=kind,
                owner_grade=own.grade,
                challenger_grade=live[0].proposed_grade if live else None,
                evidence_ids=list(
                    dict.fromkeys(
                        own.evidence_ids + [i for ch in live for i in ch.evidence_ids]
                    )
                ),
            )
        )
    return disagreements


def _stalled(prev: Disagreement | None, cur: Disagreement) -> bool:
    """진전 없음: 앞 회차에도 충돌이었고 소유자의 등급과 근거가 그대로다."""
    # ponytail: 이견 기록만으로 견준다. 기록의 근거는 두 쪽을 합친 것이라, 소유자의 근거가
    # 이의의 근거 안에서만 바뀌면 "그대로" 로 읽는다 (검토 필요로 일찍 끝난다 — 사람이 보는 쪽).
    # 정확히 재려면 Disagreement 에 소유자 근거 칸을 따로 둔다 (약속 코드 개정).
    return (
        prev is not None
        and prev.kind in CONFLICTS
        and prev.owner_grade == cur.owner_grade
        and set(prev.evidence_ids) == set(cur.evidence_ids)
    )


def to_reevaluate(
    history: list[Disagreement], round_: int, policy: EvaluationPolicy
) -> list[Disagreement]:
    """이번 회차의 충돌 가운데 소유자가 다시 평가할 것. 비어 있으면 조정을 끝내고 집계한다."""

    if round_ >= policy.max_rounds:
        return []
    before = {d.criterion_id: d for d in history if d.round == round_ - 1}
    return [
        d
        for d in history
        if d.round == round_
        and d.kind in CONFLICTS
        and not _stalled(before.get(d.criterion_id), d)
    ]


def aggregate(
    tech: EvaluatorOutput,
    hr: EvaluatorOutput,
    policy: EvaluationPolicy,
    history: list[Disagreement],
    round_: int,
) -> dict[str, CriterionResult]:
    """규칙 기반 집계 (Consensus Aggregator). 기준마다 결과 하나 — 평가 출력 계약 (설계서 06).

    이번 회차 (round_) 의 detect() 기록이 history 에 들어 있어야 한다. 조정이 끝난 뒤에 부른다.
    """
    now = {d.criterion_id: d for d in history if d.round == round_}
    results: dict[str, CriterionResult] = {}
    for c in CRITERIA:
        own, challenges = _sides(c, tech, hr, policy)
        record = now.get(c)
        if record is None:
            status = "확정"
        elif record.kind == "정보 부족":
            status = "unknown"
        else:
            status = "검토 필요"

        last = max(
            (d.round for d in history if d.criterion_id == c and d.kind in CONFLICTS),
            default=0,
        )
        results[c] = CriterionResult(
            criterion_id=c,
            owner=policy.owners[c],
            grade=own.grade if status == "확정" else None,
            status=status,
            evidence_ids=own.evidence_ids,
            rationale=own.rationale,
            challenges=challenges,
            round=min(last + 1, round_),
            rubric_version=policy.rubric_version,
        )
    return results
