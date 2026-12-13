"""INTERIM card renderer — stands in for 영민's CardData model and Markdown renderer.

Delete this module when the common renderer is merged; wiring is the only
place that names it (``InterimCardRenderer``). Nothing else may import it.

It renders the eight body sections of notion-card-design-v2 §4 from the
domain Card alone: no LLM call, no inferred data. Rules kept from the design:
- Salary band amounts and the over-band percentage are never shown; only the
  lookup status is (Salary C안).
- Selection state (현재 선별, 선별 버전) is not in the body: it lives in DB
  properties and changes without re-rendering (proposal, see the PR).
- render_card(Card) is the contract, so the body shows only what the Card
  holds: results_version is not shown (it is not on the Card), and the
  salary status comes from ``salary_status_of`` (temporary).
- Applicant text is flattened to one line and table pipes are escaped, so it
  cannot open new Markdown blocks.
"""

from job_matching.application.models.salary import (
    SalaryLookupStatus,
    salary_status_of,
)
from job_matching.domain.state import CRITERIA, Card

EXPERIENCE_KINDS = ("경력", "프로젝트", "성과")  # 희망 연봉 facts stay off the card
SALARY_TEXT = {
    SalaryLookupStatus.SUCCESS: (
        "보상 참고 조회 완료. 밴드 금액과 초과율은 카드에 싣지 않으며, "
        "희망 기본급과 세부 조건은 HR이 별도로 확인한다."
    ),
    SalaryLookupStatus.FAILED: (
        "보상 참고 조회 실패 — 재조회 대기. 평가·순위·선별과 무관하다."
    ),
    SalaryLookupStatus.NOT_APPLICABLE: (
        "희망 기본급 또는 경력 연차 정보가 부족해 조회하지 않았다. HR 확인이 필요하다."
    ),
    # Status not on the result yet (before 영민's salary_status field): failed
    # and not_applicable cannot be told apart from the Card alone.
    None: "보상 참고 정보 없음. 희망 기본급과 세부 조건은 HR이 확인한다.",
}


def _line(text: str) -> str:
    return " ".join(str(text).split())


def _cell(text: object) -> str:
    return _line(str(text)).replace("|", "\\|")


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:g}"


class InterimCardRenderer:
    version = "interim-1"

    def render(self, card: Card) -> str:
        app, result, rank = card.application, card.result, card.rank
        score = result.score
        facts = {f.id: f for f in result.facts}
        out: list[str] = [
            f"## {_line(app.name)} — {app.track} · {rank.scope} 범위 {rank.rank}위",
            "",
            "| 대표 점수 | 가능 점수 범위 | 근거 커버리지 |",
            "|---|---|---|",
            f"| {_num(score.value)} | {_num(score.low)}~{_num(score.high)} | "
            f"{_num(score.coverage)}% |",
            "",
            f"포트폴리오: {'제출' if app.portfolio_submitted else '미제출'}. "
            "근거 커버리지는 확인된 기준의 가중치 비율이며 합격 확률이 아니다. "
            "최종 채용 결정은 HR이 수행한다.",
            "",
            "## 01. 지원자 요약",
        ]
        summary = [f for f in result.facts if f.kind in EXPERIENCE_KINDS]
        out += [f"- {_line(f.claim)}" for f in summary] or ["- 요약할 경험 근거 없음"]

        out += ["", "## 02. 기준별 평가", "", "| 기준 | 등급 | 상태 | 담당 평가자 |"]
        out.append("|---|---|---|---|")
        for c, r in sorted(result.criteria.items()):
            grade = "—" if r.grade is None else r.grade
            out.append(f"| {c} {CRITERIA[c]} | {grade} | {r.status} | {r.owner} |")

        out += ["", "## 03. 평가 근거"]
        for c, r in sorted(result.criteria.items()):
            out.append(f"**{c} 평가 사유**: {_line(r.rationale) or '사유 없음'}")
            for i in r.evidence_ids:
                f = facts[i]
                out.append(f"> {f.id} · {f.source}: {_line(f.quote)}")

        out += [
            "",
            "## 04. 평가자 간 합의 결과",
            "소유 평가자의 등급이 그 기준의 등급이며, 비소유 평가자는 근거를 단 이의만 낸다. "
            "두 평가자의 점수를 평균하지 않는다.",
        ]
        for c, r in sorted(result.criteria.items()):
            challenges = (
                f"이의 {len(r.challenges)}건 ("
                + ", ".join(
                    f"{ch.about} · 근거 {', '.join(ch.evidence_ids)}"
                    for ch in r.challenges
                )
                + ")"
                if r.challenges
                else "이의 없음"
            )
            out.append(f"- {c}: {challenges} / {r.status} / 최종 {r.round}회차")

        supplement = result.supplement
        out += ["", "## 05. Unknown 및 추가 확인 사항"]
        out.append(f"- Unknown: {', '.join(score.unknown) or '없음'}")
        out.append(f"- 검토 필요: {', '.join(score.unresolved) or '없음'}")
        if not supplement.submitted:
            out.append("- 포트폴리오 보충: 미제출")
        elif supplement.ran == 0:
            out.append("- 포트폴리오 보충: 하지 않음 (Unknown 없음)")
        elif supplement.failed:
            out.append("- 포트폴리오 보충: 수집·파싱 실패, 기존 평가 유지")
        else:
            out.append(
                f"- 포트폴리오 보충: Unknown {', '.join(supplement.unknown_before) or '없음'}"
                f" → {', '.join(supplement.unknown_after) or '없음'}"
            )

        out += ["", "## 06. 면접 질문"]
        for q in card.questions:
            refs = ", ".join(filter(None, [q.criterion_id, q.source]))
            evidence = f" · 근거 {', '.join(q.evidence_ids)}" if q.evidence_ids else ""
            out.append(f"- {q.interview}: {_line(q.text)} ({refs}){evidence}")
        if not card.questions:
            out.append("- 생성된 질문 없음")

        out += ["", "## 07. 보상 참고", SALARY_TEXT[salary_status_of(result)]]

        prompts = ", ".join(
            f"{k} v{v}" for k, v in sorted(result.prompt_versions.items())
        )
        out += [
            "",
            "## 08. 재현 정보",
            f"- 정책 버전: {_line(result.policy_version)}",
            f"- 루브릭 버전: {_line(result.rubric_version)}",
            f"- 모델: {_line(result.model_name)}",
            f"- 프롬프트: {prompts or '없음'}",
            f"- 배치 ID: {_line(card.batch_id)}",
            f"- 지원서 ID: {_line(app.id)}",
        ]
        return "\n".join(out) + "\n"
