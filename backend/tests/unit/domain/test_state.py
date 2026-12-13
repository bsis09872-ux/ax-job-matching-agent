"""약속 코드 테스트 (WBS 1.7) — 가상 지원자 B 를 접수부터 카드까지 따라간다.

모델이 받아야 할 것은 받고 거절할 것은 거절하는지 본다. LLM · 네트워크 없이 돈다.
가중치 · 소유권 · 횟수 · 글자 수 기준은 테스트용 가짜 값이다 — 프로젝트의 실제 평가 정책이 아니다.
"""

import pytest
from pydantic import ValidationError

from job_matching.domain.state import (
    Application,
    Card,
    Challenge,
    CriterionEval,
    CriterionResult,
    Disagreement,
    Document,
    EvaluationPolicy,
    EvaluationResult,
    EvaluatorOutput,
    Fact,
    Ledger,
    Question,
    RankEntry,
    Risk,
    SalaryCheck,
    Score,
    SelectionPolicy,
    SelectionResult,
    SupplementRecord,
    SystemIssue,
    add_facts,
    output_issues,
)

# ── 재료 — 가상 지원자 B ─────────────────────────────────
POLICY = EvaluationPolicy(
    version="p1",
    rubric_version="r1",
    weights={"경력": {"C1": 30, "C2": 20, "C3": 20, "C4": 20, "C5": 10}},
    owners=dict.fromkeys(("C1", "C2", "C3", "C4"), "Tech Lead") | {"C5": "HR Agent"},
    max_rounds=2,
    max_supplements=1,
    min_text_chars=50,
)
MIN = POLICY.min_text_chars

RESUME = Document(
    kind="이력서",
    masked=True,
    text=(
        "[이름] 은 추천 모델 팀에서 5년 일했다. 랭킹 모델을 새로 설계해\n클릭률을 12% 올렸다. "
        "같은 평가 파이프라인을 세 서비스에 옮겼다. LangGraph, RAG, Python 을 쓴다. "
        "실험 설계 · 지표 정의 · 롤백 기준을 문서로 남겨 팀이 같은 방식으로 실험하게 했다. "
        "모델 학습과 배포를 자동화했고, 장애가 나면 롤백 절차를 직접 돌렸다. 희망 연봉은 기본급 9,000만원. "
        "연락처는 [연락처]."
    ),
)
FACTS = [
    Fact(
        id="F1",
        kind="성과",
        claim="랭킹 모델로 클릭률 12% 상승",
        quote="랭킹 모델을 새로 설계해 클릭률을 12% 올렸다.",  # 줄바꿈 차이는 같은 글자
        links=["C2"],
    ),
    Fact(
        id="F2",
        kind="기술",
        claim="LangGraph · RAG 사용",
        quote="LangGraph, RAG, Python 을 쓴다.",
        links=["C1"],
    ),
    Fact(
        id="F3",
        kind="프로젝트",
        claim="실험 기준을 문서로 남겨 팀이 같은 방식으로 실험",
        quote="실험 설계 · 지표 정의 · 롤백 기준을 문서로 남겨 팀이 같은 방식으로 실험하게 했다.",
        links=["C3", "C5"],
    ),
    Fact(
        id="F4",
        kind="희망 연봉",
        claim="희망 기본급 9,000만원",
        quote="희망 연봉은 기본급 9,000만원.",
    ),
]
LEDGER = Ledger(documents=[RESUME], facts=FACTS, min_text_chars=MIN)

# 독립 평가 1회차 — Tech Lead (C1~C4) 는 C5 에 해석 이의, HR Agent (C5) 는 F3 를 보고 근거가 아니라고 본다
NOT_OPS = "문서화이지 현업과 함께 운영한 일이 아니다"
TECH = EvaluatorOutput(
    evaluator="Tech Lead",
    evals=[
        CriterionEval(criterion_id="C1", grade=1, evidence_ids=["F2"]),
        CriterionEval(criterion_id="C2", grade=3, evidence_ids=["F1"]),
        CriterionEval(criterion_id="C3", grade=3, evidence_ids=["F3"]),
        CriterionEval(criterion_id="C4"),  # 연결된 근거가 없다 → Unknown
    ],
    challenges=[
        Challenge(
            criterion_id="C5",
            about="해석",
            claim="실험 기준을 팀이 함께 쓰게 한 것은 협업이다",
            evidence_ids=["F3"],
            proposed_grade=2,
        )
    ],
)
HR = EvaluatorOutput(
    evaluator="HR Agent",
    evals=[CriterionEval(criterion_id="C5", evidence_ids=["F3"], rationale=NOT_OPS)],
)

# 포트폴리오 보충: C4 가 Unknown 이고 포트폴리오를 냈다 → 한 번 열어 C4 근거만 찾는다
FOLIO = Document(
    kind="포트폴리오",
    masked=True,
    text="오프라인 지표와 온라인 지표가 어긋날 때 평가 기준부터 다시 세웠다.",
)
F5 = Fact(
    id="F5",
    source="포트폴리오",
    kind="프로젝트",
    claim="지표가 어긋날 때 평가 기준부터 다시 세움",
    quote="오프라인 지표와 온라인 지표가 어긋날 때 평가 기준부터 다시 세웠다.",
    links=["C4"],
)
LEDGER2 = add_facts(LEDGER, FOLIO, [F5])
SUPPLEMENT = SupplementRecord(
    submitted=True,
    ran=1,
    unknown_before=["C4"],
    unknown_after=[],
    added_fact_ids=["F5"],
)

# 기준별 결과 → 점수. C4 는 보충 뒤 3, C5 는 검토 필요
CRITERIA_B = {
    c: CriterionResult(
        criterion_id=c,
        owner=POLICY.owners[c],
        grade=g,
        status="확정",
        evidence_ids=[e],
        rubric_version="r1",
    )
    for c, g, e in (("C1", 1, "F2"), ("C2", 3, "F1"), ("C3", 3, "F3"), ("C4", 3, "F5"))
}
CRITERIA_B["C5"] = CriterionResult(
    criterion_id="C5",
    owner="HR Agent",
    status="검토 필요",
    evidence_ids=["F3"],
    rationale=NOT_OPS,
    challenges=TECH.challenges,
    round=2,
    rubric_version="r1",
)
SCORE = Score(value=44.4, low=40.0, high=50.0, coverage=90.0, unresolved=["C5"])
COMMON = dict(
    application_id="B",
    track="경력",
    facts=LEDGER2.facts,
    supplement=SUPPLEMENT,
    policy_version="p1",
    rubric_version="r1",
    model_name="(모델)",
    prompt_versions={"tech_lead": 3, "hr_agent": 2},
)
RESULT = EvaluationResult(criteria=CRITERIA_B, score=SCORE, **COMMON)
# 시스템 원인이 남은 지원자 (그 트랙의 가중치가 없다) 는 점수 없이 저장되고 순위에서 빠진다
STUCK = EvaluationResult(
    application_id="D",
    track="신입",
    supplement=SupplementRecord(submitted=False),
    issues=[SystemIssue(stage="정책", detail="신입 가중치가 없다")],
    policy_version="p1",
    rubric_version="r1",
    model_name="(모델)",
)

SELECTION = SelectionPolicy(
    version="s1", mode="ratio", ratio=0.6, ranking_scope="per_track", rounding="ceil"
)
APP = Application(
    id="B",
    name="(지원자 B)",
    track="경력",
    resume_ref="drive:abc123",
    portfolio_ref="drive:def456",
)
RANK = RankEntry(
    application_id="B", scope="경력", rank=1, value=44.4, low=40.0, high=50.0
)
QUESTION = Question(
    interview="직무",
    source="검토 필요",
    criterion_id="C5",
    evidence_ids=["F3"],
    text="실험 기준을 팀과 함께 운영하며 바꾼 사례가 있나요?",
)
CARD = Card(
    application=APP,
    result=RESULT,
    rank=RANK,
    questions=[QUESTION],
    batch_id="b1",
    selection_version="s1",
)


# ── 근거 장부 ───────────────────────────────────────────


@pytest.mark.parametrize(
    "bad",
    [
        dict(documents=[RESUME.model_copy(update={"masked": False})]),
        dict(documents=[Document(kind="이력서", masked=True, text="(이미지 PDF)")]),
        dict(
            documents=[RESUME],
            facts=[FACTS[0].model_copy(update={"quote": "클릭률을 20% 올렸다"})],
        ),
        dict(documents=[RESUME], facts=[FACTS[0], FACTS[0]]),
        dict(documents=[Document(kind="포트폴리오", masked=True, text="x" * 300)]),
    ],
    ids=["마스킹 전", "글자 추출 실패", "인용 불일치", "번호 겹침", "이력서 없음"],
)
def test_ledger_rejects_system_causes(bad):
    """시스템 원인은 장부가 받지 않는다 — Unknown 으로 넘기지 않는다."""
    with pytest.raises(ValidationError):
        Ledger(**bad, min_text_chars=MIN)


def test_text_threshold_comes_from_policy():
    """글자 추출 실패의 기준은 코드에 없다. 장부를 만들 때 정책의 값을 넣어야 한다."""
    short = Document(kind="이력서", masked=True, text="x" * 60)
    assert Ledger(documents=[short], min_text_chars=50)
    with pytest.raises(ValidationError):
        Ledger(documents=[short], min_text_chars=100)  # 같은 서류, 다른 기준
    with pytest.raises(ValidationError):
        Ledger(documents=[short])  # 기준을 주지 않으면 만들어지지 않는다


def test_supplement_keeps_existing_fact_ids():
    """포트폴리오 보충: 있던 근거 번호는 그대로 두고 새 번호만 붙인다. 같은 서류를 두 번 더하지 못한다."""
    assert [f.id for f in LEDGER2.facts] == ["F1", "F2", "F3", "F4", "F5"]
    assert LEDGER2.min_text_chars == MIN  # 기준도 그대로 이어진다
    with pytest.raises(ValidationError):  # 두 번째 보충은 받지 않는다
        add_facts(LEDGER2, FOLIO, [F5.model_copy(update={"id": "F6"})])
    with pytest.raises(ValueError, match="이미 있는 사실 ID"):
        add_facts(LEDGER, FOLIO, [F5.model_copy(update={"id": "F3"})])
    with pytest.raises(ValidationError):
        SupplementRecord(submitted=False, ran=1)
    with pytest.raises(ValidationError):
        SupplementRecord(
            submitted=True, ran=1, unknown_before=["C4"], unknown_after=["C4", "C2"]
        )


# ── 평가 정책 · 평가자 출력 ─────────────────────────────


def test_evaluation_policy_shape():
    """소유권은 정책이 준다. 가중치는 다섯 기준을 모두 갖고 합이 100 이어야 한다."""
    assert POLICY.owned_by("Tech Lead") == {"C1", "C2", "C3", "C4"}
    assert POLICY.owned_by("HR Agent") == {"C5"}
    base = POLICY.model_dump()
    with pytest.raises(ValidationError):
        EvaluationPolicy(**{**base, "weights": {"신입": {"C1": 50, "C2": 50}}})
    with pytest.raises(ValidationError):
        EvaluationPolicy(**{**base, "owners": {"C1": "Tech Lead"}})


def test_claims_need_evidence():
    """근거 없는 등급 · 이의 · 위험은 받지 않는다. 위험은 HR Agent 만 적는다."""
    with pytest.raises(ValidationError):
        CriterionEval(criterion_id="C2", grade=3)
    with pytest.raises(ValidationError):
        Challenge(criterion_id="C5", about="해석", claim="협업이다", evidence_ids=[])
    with pytest.raises(ValidationError):
        EvaluatorOutput(
            evaluator="Tech Lead",
            evals=[],
            risks=[Risk(kind="잦은 이직", evidence_ids=["F1"], question="?")],
        )


def test_output_issues():
    """출력 검증이 잡는 것: 소유 기준 빠짐 · 남의 기준에 등급 · 자기 기준에 이의 · 장부에 없는 근거 · 안 본 근거."""
    assert output_issues(TECH, LEDGER, POLICY) == []
    assert output_issues(HR, LEDGER, POLICY) == []

    def issues(out, **update):
        return output_issues(out.model_copy(update=update), LEDGER, POLICY)

    assert issues(TECH, evals=TECH.evals[:3]) == ["소유 기준 ['C4'] 을 매기지 않았다"]
    c2 = CriterionEval(criterion_id="C2", grade=2, evidence_ids=["F1"])
    assert issues(HR, evals=[*HR.evals, c2]) == [
        "소유하지 않은 기준 ['C2'] 에 등급을 매겼다 — 이의 (Challenge) 로만 낸다"
    ]
    own = Challenge(criterion_id="C5", about="사실", claim="x", evidence_ids=["F3"])
    assert issues(HR, challenges=[own]) == ["자기 기준 ['C5'] 에 이의를 냈다"]
    loose = CriterionEval(criterion_id="C2", grade=3, evidence_ids=["F9"])
    assert issues(TECH, evals=[TECH.evals[0], loose, *TECH.evals[2:]]) == [
        "C2: 장부에 없는 근거 ['F9']"
    ]
    assert issues(HR, evals=[CriterionEval(criterion_id="C5")]) == [
        "C5: 연결된 근거 ['F3'] 을 보지 않고 Unknown"
    ]


# ── 합의 · 점수 · 평가 결과 ─────────────────────────────


def test_disagreement_route_and_criterion_status():
    """이견 유형이 경로를 정한다. 확정이 아닌 기준에는 등급을 적을 수 없다."""
    c5 = Disagreement(
        round=1,
        criterion_id="C5",
        kind="해석 충돌",
        challenger_grade=2,
        evidence_ids=["F3"],
    )
    assert c5.route == "쟁점 정리"
    assert (
        Disagreement(round=1, criterion_id="C2", kind="사실 충돌").route
        == "원문 재검증"
    )
    common = dict(rubric_version="r1")
    with pytest.raises(ValidationError):  # 검토 필요인데 등급이 있다
        CriterionResult(
            criterion_id="C5", owner="HR Agent", grade=2, status="검토 필요", **common
        )
    with pytest.raises(ValidationError):  # 확정인데 근거가 없다
        CriterionResult(
            criterion_id="C2", owner="Tech Lead", grade=3, status="확정", **common
        )


def test_score_must_be_consistent():
    """점수는 말이 되어야 한다: 미해결 기준이 있으면 범위가 벌어지고, 확인된 기준이 있으면 대표 점수가 있다."""
    with pytest.raises(ValidationError):
        Score(value=44.4, low=44.4, high=44.4, coverage=90.0, unresolved=["C5"])
    with pytest.raises(ValidationError):
        Score(value=None, low=40.0, high=50.0, coverage=90.0)


def test_evaluation_result_is_traceable():
    """평가 결과는 점수와 기준별 결과가 서로 맞고, 가리키는 근거가 모두 장부에 있어야 한다."""
    assert RESULT.rankable and not STUCK.rankable
    with pytest.raises(ValidationError):  # 점수는 unknown 이라는데 결과는 검토 필요다
        EvaluationResult(
            criteria=CRITERIA_B,
            score=SCORE.model_copy(update={"unresolved": [], "unknown": ["C5"]}),
            **COMMON,
        )
    with pytest.raises(ValidationError):  # 장부에 없는 근거 F9
        loose = CRITERIA_B["C2"].model_copy(update={"evidence_ids": ["F9"]})
        EvaluationResult(criteria={**CRITERIA_B, "C2": loose}, score=SCORE, **COMMON)


def test_salary_status_matches_value():
    """보상 참고 값은 조회에 성공했을 때만 있다. 조회 실패는 순위에서 빼지 않는다."""
    check = SalaryCheck(level="L3", low=3000, high=4000, over_pct=0)

    def result(**salary):
        return EvaluationResult(criteria=CRITERIA_B, score=SCORE, **COMMON, **salary)

    assert RESULT.salary_status == "pending" and RESULT.salary is None
    assert result(salary=check, salary_status="success").salary == check
    failed = result(salary_status="failed")
    assert failed.rankable and not failed.issues
    for bad in (
        {"salary": check},  # 값은 있는데 상태가 pending
        {"salary_status": "success"},  # 성공이라는데 값이 없다
        {"salary": check, "salary_status": "not_applicable"},
        {"salary": check, "salary_status": "failed"},
        {"salary_status": "retry"},  # 없는 상태
    ):
        with pytest.raises(ValidationError):
            result(**bad)


# ── 선별 기록 · 카드 ────────────────────────────────────


def test_selection_result_matches_policy():
    """선별 기록은 정책으로 다시 계산해 견준다 — 손으로 틀린 기록을 만들 수 없다."""
    record = SelectionResult(
        batch_id="b1",
        scope="경력",
        policy=SELECTION,
        results_version="v1",
        n=4,
        target=3,  # 4 × 0.6 = 2.4 → 올림 3
        selected=["B", "A", "C", "E"],
        tie_added=1,
        excluded=["D"],
    )
    with pytest.raises(ValidationError):  # 4명 ≠ 3 + 0
        SelectionResult.model_validate(record.model_dump() | {"tie_added": 0})
    with pytest.raises(ValidationError):  # 정책 계산은 3
        SelectionResult.model_validate(record.model_dump() | {"target": 4})


def test_card_is_traceable():
    """카드는 순위에 든 지원자만, 질문은 장부에 있는 근거만 가리킨다."""
    assert CARD.application.portfolio_submitted
    base = dict(application=APP, result=RESULT, rank=RANK, batch_id="b1")
    with pytest.raises(ValidationError):  # 질문이 장부에 없는 근거를 가리킨다
        Card(
            **base,
            selection_version="s1",
            questions=[QUESTION.model_copy(update={"evidence_ids": ["F9"]})],
        )
    with pytest.raises(ValidationError):  # 순위에 들지 않은 결과
        Card(
            application=APP.model_copy(update={"id": "D"}),
            result=STUCK,
            rank=RANK.model_copy(update={"application_id": "D"}),
            batch_id="b1",
            selection_version="s1",
        )


def test_dump_and_restore():
    """저장 · 복원: 계산 칸 (route · rankable · portfolio_submitted) 이 실려도 그대로 되살아난다."""
    assert EvaluationResult.model_validate(RESULT.model_dump()) == RESULT
    assert Card.model_validate(CARD.model_dump()) == CARD
    assert Ledger.model_validate(LEDGER2.model_dump()) == LEDGER2
