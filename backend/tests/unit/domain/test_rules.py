"""순위 · 선별 규칙 테스트 (WBS 7.4) — 점수 (3.4) · 순위 (8.1) · 선별 (8.2).

LLM · 네트워크 없이 돈다. 가중치 · 비율 같은 정책 값은 테스트용 가짜 값이다 — 프로젝트의 실제 평가 정책이
아니다 (실제 값은 비공개 정책 파일에만 있다). 여기서 보는 것은 값이 아니라 계산 규칙이다.
"""

import random

import pytest
from pydantic import ValidationError

from job_matching.domain.eval_weights import finalize, score, score_results
from job_matching.domain.ranking import rank_batch
from job_matching.domain.selection import select_batch
from job_matching.domain.state import (
    CRITERIA,
    Application,
    CriterionResult,
    Document,
    EvaluationPolicy,
    EvaluationResult,
    Fact,
    Ledger,
    SelectionPolicy,
    SupplementRecord,
    SystemIssue,
)

W = {"C1": 30, "C2": 20, "C3": 20, "C4": 20, "C5": 10}
OWNERS = dict.fromkeys(("C1", "C2", "C3", "C4"), "Tech Lead") | {"C5": "HR Agent"}
POLICY = EvaluationPolicy(
    version="p1",
    rubric_version="r1",
    weights={"경력": W},
    owners=OWNERS,
    max_rounds=2,
    max_supplements=1,
    min_text_chars=50,
)
FACT = Fact(id="F1", kind="성과", claim="x", quote="x")
LEDGER = Ledger(
    documents=[Document(kind="이력서", masked=True, text="x" * 50)],
    facts=[FACT],
    min_text_chars=POLICY.min_text_chars,
)

# 가상 지원자의 등급 (None = 등급 없음). 점수는 위의 가짜 가중치로 낸 값이다.
A = {"C1": 3, "C2": 4, "C3": 2, "C4": 2, "C5": 4}  # 대표 점수 63.3
B = {"C1": 1, "C2": 3, "C3": 3, "C4": 3, "C5": None}  # 44.4 — C5 는 검토 필요
C = {"C1": 4, "C2": 3, "C3": 3, "C4": 2, "C5": 3}  # 70.0


def selection(**changes) -> SelectionPolicy:
    """테스트용 선별 정책 (가짜 값). 기본은 비율 모드 0.6 · 트랙별 순위 · 올림."""
    base = dict(version="s1", mode="ratio", ranking_scope="per_track", rounding="ceil")
    if changes.get("mode", "ratio") == "ratio":
        base["ratio"] = 0.6
    return SelectionPolicy(**{**base, **changes})


def criteria(grades: dict, review=()) -> dict:
    """등급 표 → 기준별 결과. 등급이 없는 기준은 review 에 들었으면 검토 필요, 아니면 unknown."""
    out = {}
    for c in CRITERIA:
        g = grades.get(c)
        status = "확정" if g is not None else "검토 필요" if c in review else "unknown"
        out[c] = CriterionResult(
            criterion_id=c,
            owner=POLICY.owners[c],
            grade=g,
            status=status,
            evidence_ids=["F1"] if g is not None else [],
            rubric_version="r1",
        )
    return out


def result(app_id: str, grades: dict, track="경력", review=()) -> EvaluationResult:
    """순위에 드는 평가 결과."""
    crit = criteria(grades, review)
    return EvaluationResult(
        application_id=app_id,
        track=track,
        criteria=crit,
        score=score_results(crit, W),
        facts=[FACT],
        supplement=SupplementRecord(submitted=False),
        policy_version="p1",
        rubric_version="r1",
        model_name="(모델)",
    )


def stuck(app_id: str, track="신입") -> EvaluationResult:
    """시스템 원인이 남은 평가 결과 — 점수 없이 저장되고 순위에서 빠진다."""
    return EvaluationResult(
        application_id=app_id,
        track=track,
        supplement=SupplementRecord(submitted=False),
        issues=[SystemIssue(stage="정책", detail="신입 가중치가 없다")],
        policy_version="p1",
        rubric_version="r1",
        model_name="(모델)",
    )


def batch() -> list[EvaluationResult]:
    """스키마 문서 §2-3 의 배치: 경력 A · B · C · E (B 와 E 는 같은 점수) + 신입 D (가중치 없음)."""
    return [
        result("A", A),
        result("B", B, review={"C5"}),
        result("C", C),
        stuck("D"),
        result("E", B, review={"C5"}),
    ]


def pick(app_id: str, track="경력") -> dict:
    """finalize() 에 넣을 지원자 State 조각."""
    return {
        "application": Application(
            id=app_id, name="(지원자)", track=track, resume_ref="drive:x"
        ),
        "policy": POLICY,
        "ledger": LEDGER,
    }


# ── 점수 (3.4) ──────────────────────────────────────────


def test_score_formula():
    """설계서 06 의 식: 전부 1등급 0점 · 전부 4등급 100점 · 확인된 기준이 없으면 대표 점수 없음."""
    assert score(dict.fromkeys(W, 1), W).value == 0.0
    assert score(dict.fromkeys(W, 4), W).value == 100.0

    none = score(dict.fromkeys(W), W)
    assert (none.value, none.low, none.high, none.coverage) == (None, 0.0, 100.0, 0.0)

    b = score_results(criteria(B, review={"C5"}), W)
    assert (b.value, b.low, b.high, b.coverage) == (44.4, 40.0, 50.0, 90.0)
    assert (b.unknown, b.unresolved) == ([], ["C5"])
    u = score_results(criteria(B), W)
    assert (u.unknown, u.unresolved, u.value) == (["C5"], [], 44.4)


def test_finalize_builds_rankable_result():
    """점수 노드: 기준별 결과가 다 있으면 점수를 내고 순위에 드는 결과를 만든다."""
    out = finalize({**pick("B"), "criteria": criteria(B, review={"C5"})})
    assert out["score"].value == 44.4
    assert out["result"].rankable and out["result"].policy_version == "p1"
    assert "system_issues" not in out
    assert out["result"].salary_status == "pending"
    failed = finalize(
        {**pick("B"), "criteria": criteria(B, review={"C5"}), "salary_status": "failed"}
    )
    assert failed["result"].salary_status == "failed" and failed["result"].rankable


def test_missing_track_weights_stops_with_policy_issue():
    """가중치가 없는 트랙 (신입) 은 점수 없이 SystemIssue("정책") 로 멈춘다 — 0점이 아니다."""
    out = finalize({**pick("D", track="신입"), "criteria": criteria(A)})
    assert out["score"] is None
    assert [i.stage for i in out["system_issues"]] == ["정책"]
    assert not out["result"].rankable


def test_earlier_system_issue_blocks_scoring():
    """앞 단계의 시스템 원인이 남아 있으면 점수를 내지 않고, 그 원인을 결과에 싣는다."""
    earlier = SystemIssue(
        stage="평가 출력", detail="소유 기준을 매기지 않았다", retries=2
    )
    out = finalize({**pick("B"), "system_issues": [earlier]})
    assert out["score"] is None and out["result"].issues == [earlier]
    assert "system_issues" not in out


def test_incomplete_criteria_is_a_system_issue():
    """기준별 결과가 다섯 개가 아니면 빠진 기준을 Unknown 으로 채우지 않는다."""
    four = {c: r for c, r in criteria(A).items() if c != "C5"}
    out = finalize({**pick("A"), "criteria": four})
    assert [i.stage for i in out["system_issues"]] == ["평가 출력"]
    assert out["score"] is None and not out["result"].rankable


# ── 순위 (8.1) ──────────────────────────────────────────


def test_same_input_twice_gives_same_ranking_and_selection():
    """같은 입력을 두 번 넣으면 순위와 선별이 같다. 입력 순서를 섞어도 같다."""
    policy = selection()
    first = rank_batch(batch())
    again = rank_batch(batch())
    assert first == again

    shuffled = batch()
    random.Random(7).shuffle(shuffled)
    assert rank_batch(shuffled) == first

    kw = dict(batch_id="b1", results_version="v1")
    assert select_batch(first, batch(), policy, **kw) == select_batch(
        rank_batch(shuffled), shuffled, policy, **kw
    )


def test_ties_share_a_rank():
    """같은 대표 점수는 같은 순위다 — 1, 2, 2, 4."""
    rows = [
        result("a", dict.fromkeys(W, 4)),
        result("b", dict.fromkeys(W, 3)),
        result("c", dict.fromkeys(W, 3)),
        result("d", dict.fromkeys(W, 1)),
    ]
    assert [(e.application_id, e.rank) for e in rank_batch(rows)] == [
        ("a", 1),
        ("b", 2),
        ("c", 2),
        ("d", 4),
    ]


def test_system_issue_is_not_ranked():
    """시스템 원인이 남은 지원자와 대표 점수가 없는 지원자는 순위 확정에서 빠진다."""
    no_evidence = result(
        "Z", {}
    )  # 다섯 기준 모두 unknown → Coverage 0 → 대표 점수 없음
    assert no_evidence.score.value is None and not no_evidence.rankable
    ranked = {e.application_id for e in rank_batch([*batch(), no_evidence])}
    assert ranked == {"A", "B", "C", "E"}  # D (시스템 원인) · Z (점수 없음) 는 없다


def test_ranking_scope():
    """per_track 은 트랙마다 따로, all 은 한 줄로 세운다."""
    rows = [*batch(), result("N", A, track="신입")]
    per_track = rank_batch(rows, "per_track")
    assert [(e.scope, e.application_id, e.rank) for e in per_track] == [
        ("신입", "N", 1),
        ("경력", "C", 1),
        ("경력", "A", 2),
        ("경력", "B", 3),
        ("경력", "E", 3),
    ]
    together = rank_batch(rows, "all")
    assert [(e.scope, e.application_id, e.rank) for e in together] == [
        ("전체", "C", 1),
        ("전체", "A", 2),
        ("전체", "N", 2),
        ("전체", "B", 4),
        ("전체", "E", 4),
    ]


# ── 선별 (8.2) ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("policy", "n", "expected"),
    [
        (selection(), 100, 60),  # ratio 0.6
        (selection(ratio=0.07), 100, 7),  # 100 × 0.07 = 7.000000000000001 → 8 이 아니다
        (selection(mode="count", top_k=30), 100, 30),
        (
            selection(mode="hiring_multiplier", hiring_target=10, multiplier=3),
            100,
            30,
        ),
        (selection(), 0, 0),  # 지원자가 없으면 선별 대상도 없다
        (
            selection(mode="count", top_k=30),
            12,
            12,
        ),  # 지원자보다 많이 고를 수 없다
        (selection(), 4, 3),  # 4 × 0.6 = 2.4 → 올림 3
        (selection(rounding="floor"), 4, 2),  # 내림이면 2
    ],
)
def test_target_by_mode(policy, n, expected):
    """모드별 목표 인원 — 통합 설계서 03 의 표 (N = 100) 와 N = 0."""
    assert policy.target(n) == expected


def test_boundary_ties_are_all_selected():
    """경계 동점자는 목표 인원을 넘겨서라도 모두 넣는다 — 스키마 문서 §2-3 의 7단계."""
    results = batch()
    new_grad, experienced = select_batch(
        rank_batch(results),
        results,
        selection(),
        batch_id="b1",
        results_version="v1",
    )

    assert (experienced.scope, experienced.n, experienced.target) == ("경력", 4, 3)
    assert experienced.selected == ["C", "A", "B", "E"]
    assert experienced.tie_added == 1 and experienced.excluded == []

    assert (new_grad.scope, new_grad.n, new_grad.target) == ("신입", 0, 0)
    assert new_grad.selected == [] and new_grad.excluded == ["D"]


def test_empty_batch():
    """지원자가 없는 배치 — 순위도 선별 기록도 없다."""
    assert rank_batch([]) == []
    assert select_batch([], [], selection(), batch_id="b", results_version="v") == []


@pytest.mark.parametrize(
    "bad",
    [
        dict(mode="count", top_k=30, ratio=0.5),  # 쓰지 않는 값이 섞였다
        dict(mode="count"),  # 필요한 값이 없다
        dict(ratio=0),  # 0 초과여야 한다
        dict(ratio=1.5),  # 1 이하여야 한다
        dict(mode="hiring_multiplier", hiring_target=10, multiplier=float("inf")),
        dict(include_boundary_ties=False),  # 경계 동점 포함은 고정이다
        dict(mode="score_threshold"),  # 절대 점수 기준은 지원 모드가 아니다 (설계서 03)
    ],
)
def test_bad_selection_policy_is_rejected(bad):
    """상충하거나 잘못된 선별 설정은 만들어지지 않는다."""
    with pytest.raises(ValidationError):
        selection(**bad)


def test_reselect_does_not_touch_evaluation_results():
    """선별 설정만 바꿔 다시 선별한다 — 평가 결과와 순위는 그대로다 (LLM 평가를 다시 돌리지 않는다)."""
    results = batch()
    before = [r.model_dump() for r in results]
    ranking = rank_batch(results)
    kw = dict(batch_id="b1", results_version="v1")

    by_ratio = select_batch(ranking, results, selection(), **kw)
    by_count = select_batch(ranking, results, selection(mode="count", top_k=1), **kw)
    assert by_ratio[-1].selected == ["C", "A", "B", "E"]
    assert by_count[-1].selected == ["C"] and by_count[-1].policy.mode == "count"

    assert [r.model_dump() for r in results] == before
    assert rank_batch(results) == ranking


# ── 정책 모델에는 기본값이 없다 ─────────────────────────


@pytest.mark.parametrize("missing", ["version", "mode", "ranking_scope", "rounding"])
def test_selection_policy_has_no_defaults(missing):
    """선별 정책의 칸이 하나라도 빠지면 만들어지지 않는다 — 코드가 값을 대신 채우지 않는다."""
    data = selection().model_dump()
    del data[missing]
    with pytest.raises(ValidationError):
        SelectionPolicy.model_validate(data)


@pytest.mark.parametrize(
    "missing", ["owners", "max_rounds", "max_supplements", "min_text_chars"]
)
def test_evaluation_policy_has_no_defaults(missing):
    """평가 정책도 같다. 소유권 · 횟수 · 글자 수 기준은 정책 파일에서만 온다."""
    data = POLICY.model_dump()
    del data[missing]
    with pytest.raises(ValidationError):
        EvaluationPolicy.model_validate(data)
