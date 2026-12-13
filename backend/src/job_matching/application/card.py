"""card.py — 평가 카드 (Card) 를 Markdown 으로 만든다 (WBS 5.4).

템플릿은 같은 폴더의 card.md.j2 다. Notion 발행 (4.3) 과 결과 화면 (5.3) 이 이 함수의 출력을 같이 쓴다.
템플릿 파일을 읽으므로 domain 밖에 둔다. 점수 · 순위 · 상태는 다시 계산하지 않는다 — Card 에 담긴 것을
고르고 묶어서 옮겨 적기만 한다. 같은 Card 는 언제나 같은 글자를 낸다 (발행 쪽이 이 출력의 해시로 갱신을 가린다).
"""

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from job_matching.domain.state import CRITERIA, Card, Fact

SUMMARY_MAX = 3  # 지원자 요약에 싣는 줄 수의 상한


def _cell(value: object) -> str:
    """표의 칸 · 목록 한 줄에 넣을 글자로: 줄바꿈과 겹친 공백은 한 칸으로, | 는 \\| 로."""
    return " ".join(str(value).split()).replace("|", "\\|")


def _status(value: str) -> str:
    """상태를 카드에 적는 글자로. 약속 코드의 "unknown" 만 제목과 같은 표기 (Unknown) 로 바꾼다."""
    return "Unknown" if value == "unknown" else value


def _summary(card: Card) -> list[tuple[str, Fact]]:
    """지원자 요약: 확정된 기준을 등급이 높은 순으로, 그 기준의 첫 근거를 (기준, 사실) 로."""
    facts = {f.id: f for f in card.result.facts}
    confirmed = [
        r
        for c in CRITERIA
        if (r := card.result.criteria[c]).status == "확정" and r.grade is not None
    ]
    picked: dict[str, str] = {}  # 사실 ID → 그 사실을 처음 고른 기준
    for r in sorted(confirmed, key=lambda r: -r.grade):
        picked.setdefault(r.evidence_ids[0], r.criterion_id)
    return [(c, facts[i]) for i, c in picked.items()][:SUMMARY_MAX]


def _evidence(card: Card) -> tuple[list[dict], list[Fact]]:
    """근거를 기준별로 묶는다. 사실은 처음 나온 기준에서만 인용하고, 뒤에서는 번호로 가리킨다."""
    facts = {f.id: f for f in card.result.facts}
    seen: set[str] = set()
    groups = []
    for c in CRITERIA:
        r = card.result.criteria[c]
        ids = list(
            dict.fromkeys(
                r.evidence_ids + [i for ch in r.challenges for i in ch.evidence_ids]
            )
        )
        groups.append(
            {
                "id": c,
                "result": r,
                "new": [facts[i] for i in ids if i not in seen],
                "again": [i for i in ids if i in seen],
            }
        )
        seen.update(ids)
    return groups, [f for f in card.result.facts if f.id not in seen]


def _portfolio(card: Card) -> str:
    """포트폴리오 한 줄: 제출 여부와 보충 상태만. 보충으로 무엇이 달라졌는지는 싣지 않는다."""
    if not card.application.portfolio_submitted:
        return "미제출"
    sup = card.result.supplement
    state = "실패" if sup.failed else "실행함" if sup.ran else "실행 안 함"
    return f"제출 · 보충 {state}"


_NO_SALARY = {
    "not_applicable": "가정 밴드에 견줄 수 없다. 희망 기본급과 연차를 면접에서 확인한다.",
    "failed": "보상 참고를 조회하지 못했다. 재조회가 필요하다.",
    "pending": "보상 참고를 아직 조회하지 않았다.",
}


def _salary(card: Card) -> str:
    """보상 참고 한 줄: 참고 레벨과 상태만. 밴드 금액과 넘은 폭은 싣지 않는다."""
    res = card.result
    if res.salary_status != "success":
        return _NO_SALARY[res.salary_status]
    pay = res.salary
    where = "상한을 넘는다" if pay.over_pct > 0 else "안에 있다"
    return f"참고 레벨 {pay.level} · 희망 기본급이 가정 밴드 {where}."


_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parent),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)
_ENV.filters["cell"] = _cell
_ENV.filters["status"] = _status


def render_card(card: Card) -> str:
    """평가 카드 한 장을 Markdown 으로. 합불 판정은 싣지 않는다."""
    evidence, rest = _evidence(card)
    return _ENV.get_template("card.md.j2").render(
        card=card,
        criteria=CRITERIA,
        summary=_summary(card),
        evidence=evidence,
        rest=rest,
        portfolio=_portfolio(card),
        salary=_salary(card),
    )
