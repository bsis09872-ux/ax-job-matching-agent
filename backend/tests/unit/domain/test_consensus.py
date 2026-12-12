"""합의 규칙 테스트 (WBS 3.6) — 이견 판별 · 재평가 대상 · 집계.

LLM · 네트워크 없이 돈다. 가상 지원자 B 의 답안지를 따라간다:
C1~C3 확정, C4 Unknown, C5 는 해석 충돌 → 한도까지 같으면 검토 필요 · 등급 비움 · 이의는 남는다.
가중치 · 소유권 · 회차 한도는 테스트용 가짜 값이다 — 프로젝트의 실제 평가 정책이 아니다.
"""

from job_matching.domain.consensus import aggregate, detect, to_reevaluate
from job_matching.domain.eval_weights import score_results
from job_matching.domain.state import (
    Challenge,
    CriterionEval,
    EvaluationPolicy,
    EvaluatorOutput,
)

W = {"C1": 30, "C2": 20, "C3": 20, "C4": 20, "C5": 10}
POLICY = EvaluationPolicy(
    version="p1",
    rubric_version="r1",
    weights={"경력": W},
    owners=dict.fromkeys(("C1", "C2", "C3", "C4"), "Tech Lead") | {"C5": "HR Agent"},
    max_rounds=2,
    max_supplements=1,
    min_text_chars=50,
)
POLICY3 = POLICY.model_copy(update={"max_rounds": 3})

C5_CHALLENGE = Challenge(
    criterion_id="C5",
    about="해석",
    claim="실험 기준을 팀이 함께 쓰게 한 것은 협업이다",
    evidence_ids=["F3"],
    proposed_grade=2,
)


def tech(*challenges: Challenge) -> EvaluatorOutput:
    """Tech Lead 의 답안지: C1 1 · C2 3 · C3 3 · C4 Unknown. 이의는 인자로 받는다."""
    return EvaluatorOutput(
        evaluator="Tech Lead",
        evals=[
            CriterionEval(criterion_id="C1", grade=1, evidence_ids=["F2"]),
            CriterionEval(criterion_id="C2", grade=3, evidence_ids=["F1"]),
            CriterionEval(criterion_id="C3", grade=3, evidence_ids=["F3"]),
            CriterionEval(criterion_id="C4"),
        ],
        challenges=list(challenges),
    )


def hr(grade=None, evidence=("F3",), round_=1, challenges=()) -> EvaluatorOutput:
    """HR Agent 의 답안지: C5 하나. 기본은 Unknown (F3 를 보았지만 근거가 아니라고 본다)."""
    return EvaluatorOutput(
        evaluator="HR Agent",
        round=round_,
        evals=[
            CriterionEval(
                criterion_id="C5",
                grade=grade,
                evidence_ids=list(evidence),
                rationale="문서화이지 현업과 함께 운영한 일이 아니다",
            )
        ],
        challenges=list(challenges),
    )


def kinds(disagreements) -> list[tuple]:
    """(기준, 유형) 만 뽑아 견주기 쉽게."""
    return [(d.criterion_id, d.kind) for d in disagreements]


def test_applicant_b_walkthrough():
    """스키마 문서 §2-3 의 4단계를 그대로 따라간다 (완료 기준)."""
    t, h1 = tech(C5_CHALLENGE), hr()

    # 1회차: C4 는 근거가 없어 정보 부족, C5 는 해석 충돌 → 쟁점 정리 뒤 HR Agent 만 다시 평가
    first = detect(t, h1, POLICY, 1)
    assert kinds(first) == [("C4", "정보 부족"), ("C5", "해석 충돌")]
    (c5,) = to_reevaluate(first, 1, POLICY)
    assert (c5.criterion_id, c5.route) == ("C5", "쟁점 정리")
    assert (c5.owner_grade, c5.challenger_grade, c5.evidence_ids) == (None, 2, ["F3"])

    # 2회차: HR Agent 가 같은 답을 냈다 → 한도 (2회) 에 닿았으므로 더 묻지 않는다
    h2 = hr(round_=2)
    history = first + detect(t, h2, POLICY, 2)
    assert [d.round for d in history] == [1, 1, 2, 2]
    assert to_reevaluate(history, 2, POLICY) == []

    got = aggregate(t, h2, POLICY, history, 2)
    assert [(c, r.status, r.grade, r.round) for c, r in got.items()] == [
        ("C1", "확정", 1, 1),
        ("C2", "확정", 3, 1),
        ("C3", "확정", 3, 1),
        ("C4", "unknown", None, 1),
        ("C5", "검토 필요", None, 2),
    ]
    # 이의는 등급을 바꾸지 못하지만 결과에 남는다. 소유자가 본 근거와 이유도 남는다
    assert got["C5"].challenges == [C5_CHALLENGE]
    assert got["C5"].owner == "HR Agent" and got["C5"].evidence_ids == ["F3"]
    assert got["C5"].rationale.startswith("문서화이지")

    # 집계 결과는 점수 (3.4) 로 그대로 넘어간다: 보충 전이라 C4 · C5 가 범위만 벌린다
    s = score_results(got, W)
    assert (s.value, s.low, s.high, s.coverage) == (38.1, 26.7, 56.7, 70.0)
    assert (s.unknown, s.unresolved) == (["C4"], ["C5"])


def test_no_challenge_means_no_disagreement():
    """다른 평가 축의 점수 차이는 이견이 아니다 — 이의가 없으면 바로 집계한다."""
    # Tech Lead 는 C2 에 3, HR Agent 는 C5 에 1. 등급이 달라도 서로 다른 기준이다
    t, h = tech(), hr(grade=1)
    first = detect(t, h, POLICY, 1)
    assert kinds(first) == [("C4", "정보 부족")]  # Unknown 은 충돌이 아니라 보충 루프로
    assert to_reevaluate(first, 1, POLICY) == []
    got = aggregate(t, h, POLICY, first, 1)
    assert (got["C5"].status, got["C5"].grade) == ("확정", 1)


def test_same_grade_challenge_is_recorded_but_not_a_disagreement():
    """이의의 제안 등급이 소유자의 등급과 같으면 이견으로 세지 않는다. 이의는 결과에 남는다."""
    t, h = tech(C5_CHALLENGE), hr(grade=2)
    first = detect(t, h, POLICY, 1)
    assert kinds(first) == [("C4", "정보 부족")]
    got = aggregate(t, h, POLICY, first, 1)
    assert (got["C5"].status, got["C5"].grade) == ("확정", 2)
    assert got["C5"].challenges == [C5_CHALLENGE]


def test_challenge_without_proposed_grade_is_a_disagreement():
    """제안 등급이 없는 이의는 소유자와 같다고 볼 근거가 없으므로 이견이다."""
    bare = C5_CHALLENGE.model_copy(update={"proposed_grade": None})
    (d,) = to_reevaluate(detect(tech(bare), hr(grade=2), POLICY, 1), 1, POLICY)
    assert (d.kind, d.owner_grade, d.challenger_grade) == ("해석 충돌", 2, None)


def test_fact_challenge_goes_to_recheck():
    """사실을 다투는 이의가 하나라도 있으면 사실 충돌이다 — 원문 재검증이 해석보다 먼저다."""
    fact = Challenge(
        criterion_id="C2",
        about="사실",
        claim="클릭률 12% 는 팀 전체의 성과로 적혀 있다",
        evidence_ids=["F1"],
        proposed_grade=2,
    )
    first = detect(tech(C5_CHALLENGE), hr(challenges=[fact]), POLICY, 1)
    assert kinds(first) == [
        ("C2", "사실 충돌"),
        ("C4", "정보 부족"),
        ("C5", "해석 충돌"),
    ]
    assert [d.route for d in to_reevaluate(first, 1, POLICY)] == [
        "원문 재검증",
        "쟁점 정리",
    ]
    # 같은 기준에 사실 이의와 해석 이의가 함께 오면 사실 충돌이다
    both = hr(challenges=[fact.model_copy(update={"about": "해석"}), fact])
    assert kinds(detect(tech(), both, POLICY, 1))[0] == ("C2", "사실 충돌")


def test_owner_moves_and_conflict_resolves():
    """재평가에서 소유자가 이의의 제안과 같은 등급을 내면 충돌이 풀리고, 새 등급으로 확정한다."""
    t = tech(C5_CHALLENGE)
    first = detect(t, hr(), POLICY, 1)
    h2 = hr(grade=2, round_=2)
    history = first + detect(t, h2, POLICY, 2)
    assert kinds(history[2:]) == [("C4", "정보 부족")]
    got = aggregate(t, h2, POLICY, history, 2)
    # 등급은 소유자가 낸 것이다 (이의의 제안을 옮겨 적은 것이 아니다). 재평가한 회차가 남는다
    assert (got["C5"].status, got["C5"].grade, got["C5"].round) == ("확정", 2, 2)
    assert got["C1"].round == 1


def test_stalled_owner_ends_early():
    """한도가 3회여도, 소유자의 등급과 근거가 앞 회차와 같으면 2회차에서 끝낸다."""
    t = tech(C5_CHALLENGE)
    history = detect(t, hr(), POLICY3, 1)
    assert len(to_reevaluate(history, 1, POLICY3)) == 1
    history += detect(t, hr(round_=2), POLICY3, 2)
    assert to_reevaluate(history, 2, POLICY3) == []
    got = aggregate(t, hr(round_=2), POLICY3, history, 2)
    assert (got["C5"].status, got["C5"].round) == ("검토 필요", 2)


def test_progress_keeps_going_until_the_limit():
    """소유자의 답이 달라졌는데 충돌이 남았으면 한도까지 다시 묻는다. 한도에서도 남으면 검토 필요."""
    t = tech(C5_CHALLENGE)
    history = detect(t, hr(), POLICY3, 1)
    # 2회차: Unknown → 1 (근거 F3). 제안 2 와 여전히 다르지만 답이 달라졌다 → 한 번 더
    history += detect(t, hr(grade=1, round_=2), POLICY3, 2)
    assert [d.criterion_id for d in to_reevaluate(history, 2, POLICY3)] == ["C5"]
    # 3회차: 한도. 더 묻지 않고, 소유자의 등급 1 로 확정하지도 않는다
    h3 = hr(grade=1, round_=3)
    history += detect(t, h3, POLICY3, 3)
    assert to_reevaluate(history, 3, POLICY3) == []
    got = aggregate(t, h3, POLICY3, history, 3)
    assert (got["C5"].status, got["C5"].grade, got["C5"].round) == (
        "검토 필요",
        None,
        3,
    )


def test_given_kinds_get_a_route_and_no_grade():
    """정책 충돌 · 시스템 오류는 앞 단계가 넘겨준다. 경로만 붙이고, 등급을 확정하지 않는다."""
    t, h = tech(C5_CHALLENGE), hr()
    first = detect(t, h, POLICY, 1, given={"C2": "정책 충돌", "C5": "시스템 오류"})
    assert [(d.criterion_id, d.kind, d.route) for d in first] == [
        ("C2", "정책 충돌", "사람 확인 · 동일 배치 재적용"),
        ("C4", "정보 부족", "Unknown 유지 · 보충"),
        ("C5", "시스템 오류", "재처리"),  # 이의가 있어도 넘겨받은 유형이 먼저다
    ]
    assert to_reevaluate(first, 1, POLICY) == []  # 재평가로 풀 일이 아니다
    got = aggregate(t, h, POLICY, first, 1)
    assert (got["C2"].status, got["C2"].grade) == ("검토 필요", None)


def test_same_sheets_twice_give_the_same_result():
    """같은 답안지를 두 번 넣으면 이견 기록도 집계도 같다."""
    t, h = tech(C5_CHALLENGE), hr()
    assert detect(t, h, POLICY, 1) == detect(t, h, POLICY, 1)
    history = detect(t, h, POLICY, 1)
    assert aggregate(t, h, POLICY, history, 1) == aggregate(t, h, POLICY, history, 1)
