"""카드 템플릿 테스트 (WBS 5.4) — 가상 지원자 B 의 카드.

카드 설계 v3 의 여덟 묶음이 순서대로 실리는지, 합불 판정 문구가 없는지, 요약이 정한 규칙대로 골라지는지,
장부의 사실이 한 번씩 인용되는지, 포트폴리오와 보상은 상태만 보이는지, 서류에서 온 글이 카드 모양을 깨지 않는지 본다.
"""

from job_matching.application.card import render_card
from job_matching.domain.state import (
    Application,
    Card,
    Challenge,
    CriterionResult,
    Document,
    EvaluationResult,
    Fact,
    Ledger,
    Question,
    RankEntry,
    SalaryCheck,
    Score,
    SupplementRecord,
)

RESUME = (
    "[이름] 은 추천 모델 팀에서 5년 일했다. 랭킹 모델을 새로 설계해 클릭률을 12% 올렸다. "
    "같은 평가 파이프라인을 세 서비스에 옮겼다. LangGraph, RAG, Python 을 쓴다. "
    "실험 설계 · 지표 정의 · 롤백 기준을 문서로 남겨 팀이 같은 방식으로 실험하게 했다. "
    "모델 학습과 배포를 자동화했고, 장애가 나면 롤백 절차를 직접 돌렸다. "
    "희망 연봉은 기본급 9,000만원. 연락처는 [연락처]."
)
FOLIO = "오프라인 지표와 온라인 지표가 어긋날 때 평가 기준부터 다시 세웠다."


def card_b(**changes) -> Card:
    """가상 지원자 B 의 카드. changes 로 Card 의 칸을 바꿔 끼운다."""
    facts = [
        Fact(
            id="F1",
            kind="성과",
            claim="랭킹 모델로 클릭률 12% 상승",
            quote="랭킹 모델을 새로 설계해 클릭률을 12% 올렸다.",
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
            id="F5",
            source="포트폴리오",
            kind="프로젝트",
            claim="지표가 어긋날 때 평가 기준부터 다시 세움",
            quote=FOLIO,
            links=["C4"],
        ),
    ]
    Ledger(
        documents=[
            Document(kind="이력서", masked=True, text=RESUME),
            Document(kind="포트폴리오", masked=True, text=FOLIO),
        ],
        facts=facts,
        min_text_chars=50,
    )
    criteria = {
        c: CriterionResult(
            criterion_id=c,
            owner="Tech Lead",
            grade=g,
            status="확정",
            evidence_ids=[e],
            rubric_version="r1",
        )
        for c, g, e in (
            ("C1", 1, "F2"),
            ("C2", 3, "F1"),
            ("C3", 3, "F3"),
            ("C4", 3, "F5"),
        )
    }
    criteria["C5"] = CriterionResult(
        criterion_id="C5",
        owner="HR Agent",
        status="검토 필요",
        evidence_ids=["F3"],
        rationale="문서화이지 현업과 함께 운영한 일이 아니다",
        challenges=[
            Challenge(
                criterion_id="C5",
                about="해석",
                claim="실험 기준을 팀이 함께 쓰게 한 것은 협업이다",
                evidence_ids=["F3"],
                proposed_grade=2,
            )
        ],
        round=2,
        rubric_version="r1",
    )
    result = EvaluationResult(
        application_id="B",
        track="경력",
        criteria=criteria,
        score=Score(value=44.4, low=40.0, high=50.0, coverage=90.0, unresolved=["C5"]),
        facts=facts,
        supplement=SupplementRecord(
            submitted=True, ran=1, unknown_before=["C4"], added_fact_ids=["F5"]
        ),
        salary=SalaryCheck(level="L3", low=7000, high=9500, over_pct=0.0),
        salary_status="success",
        policy_version="p1",
        rubric_version="r1",
        model_name="(모델)",
        prompt_versions={"tech-lead": 3, "hr-agent": 2},
    )
    fields = dict(
        application=Application(
            id="B",
            name="(지원자 B)",
            track="경력",
            resume_ref="drive:abc123",
            portfolio_ref="drive:def456",
        ),
        result=result,
        rank=RankEntry(
            application_id="B", scope="경력", rank=3, value=44.4, low=40.0, high=50.0
        ),
        questions=[
            Question(
                interview="직무",
                source="검토 필요",
                criterion_id="C5",
                evidence_ids=["F3"],
                text="실험 기준을 팀과 함께 운영하며 바꾼 사례가 있나요?",
            )
        ],
        batch_id="b1",
        selection_version="1.0.0",
    )
    return Card(**(fields | changes))


def test_card_has_eight_parts():
    """머리 아래로 요약 · 기준별 평가 · 근거 · 합의 · Unknown · 질문 · 보상 참고 · 재현 정보가 순서대로 실린다."""
    md = render_card(card_b())
    heads = [ln for ln in md.splitlines() if ln.startswith("## ")]
    assert heads == [
        "## 01. 지원자 요약",
        "## 02. 기준별 평가",
        "## 03. 평가 근거",
        "## 04. 평가자 간 합의 결과",
        "## 05. Unknown 및 추가 확인 사항",
        "## 06. 면접 질문",
        "## 07. 보상 참고",
        "## 08. 재현 정보",
    ]
    # 머리: 이름 · 점수 요약 (대표 점수 · 가능 범위 · 기준 확인율) · 순위 (범위 안) · 이력서 원본
    assert "# 평가 카드 — (지원자 B)" in md
    assert "| 44.4 | 40.0 ~ 50.0 | 90.0% |" in md
    assert "- 순위: 경력 3위 (트랙 경력)" in md and "- 이력서 원본: drive:abc123" in md
    # 기준별 평가: 다섯 줄, C5 는 등급 없이 검토 필요
    assert "| C5 현장 안착 · 협업 | — | 검토 필요 | HR Agent |" in md
    # 합의: 들어온 이의의 수와 마지막 회차, 그리고 이의의 내용
    assert "| C5 현장 안착 · 협업 | 1건 | 2 | 검토 필요 |" in md
    assert "| C1 직무 적합 | 없음 | 1 | 확정 |" in md
    assert "**C5 에 들어온 이의** (해석 · 제안 등급 2 · 근거 F3)" in md
    # Unknown · 질문 · 재현 정보
    assert "- Unknown 기준: 없음\n" in md
    assert "- 검토 필요 기준: C5 현장 안착 · 협업\n" in md
    assert "(검토 필요 · C5 · 근거 F3)" in md and "### 문화 인터뷰\n\n- 없음" in md
    assert "- 배치 b1 · 지원자 ID B" in md and "- 선별 정책 판 1.0.0" in md
    assert "hr-agent v2 · tech-lead v3" in md


def test_summary_takes_first_evidence_of_highest_confirmed_grades():
    """요약은 확정된 기준을 등급이 높은 순으로, 그 기준의 첫 근거를 옮긴다 — 새로 쓴 글이 없다."""
    md = render_card(card_b())
    body = md.split("## 01. 지원자 요약")[1].split("## 02.")[0]
    lines = [ln for ln in body.splitlines() if ln.startswith("- ")]
    assert lines == [
        "- 랭킹 모델로 클릭률 12% 상승 (C2 임팩트 근거 · F1)",
        "- 실험 기준을 문서로 남겨 팀이 같은 방식으로 실험 (C3 실행 · 개선 사이클 · F3)",
        "- 지표가 어긋날 때 평가 기준부터 다시 세움 (C4 설계 · 검증 판단 · F5)",
    ]


def test_every_fact_is_quoted_once():
    """장부의 사실은 빠짐없이, 한 번씩 인용된다. 두 기준이 함께 쓴 사실은 뒤에서 번호로만 가리킨다."""
    base = card_b()
    spare = Fact(
        id="F6",
        kind="경력",
        claim="추천 모델 팀 5년",
        quote="추천 모델 팀에서 5년 일했다.",
    )
    more = base.result.model_copy(update={"facts": [*base.result.facts, spare]})
    md = render_card(card_b(result=more))
    for f in more.facts:
        assert md.count(f"> {f.quote}") == 1, f.id
    c5 = md.split("### C5 현장 안착 · 협업")[1].split("## 04.")[0]
    assert "앞에서 인용한 근거: F3" in c5
    assert "### 그 밖의 근거" in md and "### 그 밖의 근거" not in render_card(base)


def test_card_has_no_verdict_and_no_portfolio_bonus():
    """합불 판정 문구가 없고, 포트폴리오는 제출 여부와 보충 상태만 보인다."""
    base = card_b()
    md = render_card(base)
    for word in ("합격", "불합격", "탈락", "통과", "가점", "감점", "가산"):
        assert word not in md, word
    assert "- 포트폴리오: 제출 · 보충 실행함\n" in md
    assert "보충 전" not in md and "보충 뒤" not in md

    def with_supplement(**fields):
        sup = SupplementRecord(submitted=True, **fields)
        return card_b(result=base.result.model_copy(update={"supplement": sup}))

    assert "- 포트폴리오: 제출 · 보충 실행 안 함\n" in render_card(with_supplement())
    assert "- 포트폴리오: 제출 · 보충 실패\n" in render_card(
        with_supplement(failed=True)
    )
    plain = base.application.model_copy(update={"portfolio_ref": None})
    assert "- 포트폴리오: 미제출\n" in render_card(card_b(application=plain))


def test_salary_shows_state_only():
    """보상 참고는 참고 레벨과 상태만 싣는다. 밴드 금액과 넘은 폭은 카드에 나오지 않는다."""
    base = card_b()

    def with_salary(salary, status="success"):
        update = {"salary": salary, "salary_status": status}
        return render_card(card_b(result=base.result.model_copy(update=update)))

    inside = render_card(base)
    assert "- 참고 레벨 L3 · 희망 기본급이 가정 밴드 안에 있다." in inside
    over = with_salary(SalaryCheck(level="L3", low=7000, high=9500, over_pct=12.5))
    assert "- 참고 레벨 L3 · 희망 기본급이 가정 밴드 상한을 넘는다." in over
    none = with_salary(None, "not_applicable")
    assert "- 가정 밴드에 견줄 수 없다. 희망 기본급과 연차를 면접에서 확인한다." in none
    failed = with_salary(None, "failed")
    assert "- 보상 참고를 조회하지 못했다. 재조회가 필요하다." in failed
    assert "면접에서 확인" not in failed
    pending = with_salary(None, "pending")
    assert "- 보상 참고를 아직 조회하지 않았다." in pending
    for md in (inside, over, none, failed, pending):
        assert "점수 · 순위 · 선별에 쓰지 않았다" in md
        for hidden in ("7000", "9500", "12.5"):
            assert hidden not in md, hidden


def test_card_without_questions():
    """질문이 없으면 두 인터뷰 모두 '없음' 이다."""
    md = render_card(card_b(questions=[]))
    assert md.count("- 없음") == 2


def test_text_from_documents_cannot_break_the_card():
    """서류에서 온 글의 줄바꿈과 | 가 표의 줄 · 칸을 늘리지 못하고, 새 줄로 새어 나가지도 못한다."""
    base = card_b()
    c5 = base.result.criteria["C5"].model_copy(
        update={"rationale": "문서화다\n| C9 | 4 | 확정 | 없음 |\n## 09. 끼어든 제목"}
    )
    odd = base.result.model_copy(update={"criteria": base.result.criteria | {"C5": c5}})
    name = base.application.model_copy(update={"name": "B\n| 100 | 0 ~ 100 | 100% |"})
    md = render_card(card_b(result=odd, application=name))
    rows = [ln for ln in md.splitlines() if ln.startswith("| C")]
    assert len(rows) == 10
    assert {ln.replace("\\|", "").count("|") for ln in rows} == {5}
    assert len([ln for ln in md.splitlines() if ln.startswith("## ")]) == 8
    assert not any(ln.startswith("| 100") for ln in md.splitlines())
