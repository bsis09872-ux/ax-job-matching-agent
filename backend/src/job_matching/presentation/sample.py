"""로컬 미리보기 전용 가상 이력서와 평가 결과."""

from job_matching.domain.state import (
    Application,
    Card,
    CriterionResult,
    EvaluationResult,
    Fact,
    Question,
    RankEntry,
    Score,
    SupplementRecord,
    Track,
)

_PROJECTS = (
    ("주문 관리", "필터 변경 시 중복 요청을 제거", "주문 상태와 기간 필터"),
    ("재고 조회", "가상 스크롤을 적용", "긴 목록과 빈 목록"),
    ("배송 추적", "지도 모듈을 지연 로딩", "위치 권한과 지도 로딩 실패"),
    ("정산 내역", "차트 데이터를 캐싱", "조회 기간과 통화 변경"),
    ("상품 검색", "입력 이벤트에 디바운스를 적용", "한글 조합 입력과 검색 취소"),
    ("고객 상담", "대화 기록을 페이지 단위로 조회", "이전 대화 탐색과 신규 메시지"),
)


def sample_track(index: int) -> Track:
    return "신입" if (index - 1) % 12 in {0, 3, 5, 8, 10} else "경력"


def sample_score(index: int) -> float:
    return round(62.0 - index / 10, 1)


def sample_rank(index: int) -> int:
    """합성 점수는 지원자 번호 순으로 감소한다."""
    track = sample_track(index)
    return sum(sample_track(i) == track for i in range(1, index + 1))


def make_card(index: int, name: str) -> Card:
    """이미 순위가 있는 예시 데이터로 카드 한 장을 구성한다."""
    project, change, scenario = _PROJECTS[(index - 1) % len(_PROJECTS)]
    app = Application(
        id=f"A-{index:03d}",
        name=name,
        track=sample_track(index),
        resume_ref=f"sample-{index:03d}.pdf",
    )
    junior = app.track == "신입"
    context = "교내 팀 프로젝트" if junior else "고객사 현장 도입 프로젝트"
    facts = [
        Fact(
            id="F1",
            kind="프로젝트",
            claim=f"{project} 도구 시제품 구현"
            if junior
            else f"{project} 도구 현장 배포 및 운영",
            quote=f"{context}에서 {project} 데이터를 API로 연결하고 업무 화면을 구현했습니다.",
            links=["C1"],
        ),
        Fact(
            id="F2",
            kind="성과",
            claim=f"{project} 화면의 응답 시간 단축",
            quote=f"{'시연 환경' if junior else '고객사 운영 환경'}의 로그를 분석해 {change}했습니다. 응답 시간이 {'3초에서 2초' if junior else '2.1초에서 1.2초'}로 줄었습니다.",
            links=["C2", "C3"],
        ),
        Fact(
            id="F3",
            kind="프로젝트",
            claim="회귀 테스트 자동화",
            quote=f"{scenario} 시나리오를 자동화해 배포 전에 검증했습니다.",
            links=["C4"],
        ),
    ]
    criteria = {
        key: CriterionResult(
            criterion_id=key,
            owner="Tech Lead",
            grade=grade,
            status="확정",
            evidence_ids=[fact_id],
            rationale=reason,
            rubric_version="demo",
        )
        for key, grade, fact_id, reason in (
            (
                "C1",
                2,
                "F1",
                "팀 프로젝트에서 API 연동 시제품을 구현했다."
                if junior
                else "고객사의 업무 데이터를 연동하고 현장 도입을 담당했다.",
            ),
            ("C2", 3, "F2", "응답 시간을 개선 전후로 비교했다."),
            ("C3", 3, "F2", "로그 분석 결과를 바탕으로 성능을 개선했다."),
            ("C4", 2, "F3", "배포 전 검증을 자동화했다."),
        )
    }
    criteria["C5"] = CriterionResult(
        criterion_id="C5",
        owner="HR Agent",
        status="unknown",
        rationale="현장 사용자와 협업한 과정은 서류에 설명되어 있지 않다.",
        rubric_version="demo",
    )
    # 표시용 가상 수치이며 운영 정책이나 점수 계산 로직과 무관하다.
    value = sample_score(index)
    score = Score(
        value=value,
        low=round(value * 0.8, 2),
        high=round(value * 0.8 + 20, 2),
        coverage=80,
        unknown=["C5"],
    )
    return Card(
        application=app,
        result=EvaluationResult(
            application_id=app.id,
            track=app.track,
            criteria=criteria,
            facts=facts,
            score=score,
            supplement=SupplementRecord(
                submitted=False, unknown_before=["C5"], unknown_after=["C5"]
            ),
            policy_version="demo",
            rubric_version="demo",
            model_name="offline-demo",
        ),
        rank=RankEntry(
            application_id=app.id,
            scope=app.track,
            rank=sample_rank(index),
            value=value,
            low=score.low,
            high=score.high,
        ),
        questions=[
            Question(
                interview="직무",
                source="unknown",
                criterion_id="C5",
                text=f"{project} 시제품을 현장에 도입한다면 어떤 사용자 요구부터 검증하겠어요?"
                if junior
                else f"{project} 화면을 개선할 때 현장 사용자의 의견을 어떻게 수집하고 반영했나요?",
                evidence_ids=["F1", "F2"],
            )
        ],
        batch_id="B-241",
        selection_version="demo",
    )
