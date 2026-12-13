"""questions.py — 예상 면접 질문을 QuestionWriter 로 구현한다 (WBS 3.10).

QuestionDrafter 가 선별된 지원자 한 사람의 평가 결과 (EvaluationResult) 를 프롬프트 변수로 풀고, 관리되는
프롬프트 (PromptProvider — Langfuse) 를 채워 모델에 구조화 출력으로 묻고, 질문 목록 (list[Question]) 을
돌려준다. 질문은 카드의 "06 면접 질문" 에 실린다.

모델이 낸 질문은 problems() 로 평가 결과와 맞춰 본다. 어긋나면 오류를 내고, 배치 그래프의 questions
노드가 횟수 안에서 다시 부른 뒤 SystemIssue("발행") 로 남긴다. 순위와 선별은 그대로다.
모델이 보는 것은 variables() 가 만든 값이 전부다 — 등급 · 점수 · 순위 · 금액 · 이름은 넣지 않는다.
"""

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from job_matching.application.graph.judges import (
    ask,
    facts_text,
    one_line,
    posting_text,
)
from job_matching.application.ports import PromptProvider
from job_matching.domain.state import (
    CRITERIA,
    CriterionResult,
    EvaluationResult,
    Posting,
    Question,
)

OPEN = ("unknown", "검토 필요")


class Sheet(BaseModel):
    """모델이 채우는 질문지."""

    questions: list[Question]


def _criterion(c: CriterionResult) -> str:
    head = f"{c.criterion_id} {CRITERIA[c.criterion_id]} · {c.status}"
    if c.status not in OPEN:
        return head
    claims = "".join(
        f" · 이의: {one_line(ch.claim)} (근거 {', '.join(ch.evidence_ids)})"
        for ch in c.challenges
    )
    return (
        f"{head} · 근거 {', '.join(c.evidence_ids) or '없음'}"
        f" · 이유: {one_line(c.rationale) or '없음'}{claims}"
    )


def variables(result: EvaluationResult, posting: Posting) -> dict[str, str]:
    """프롬프트의 {{이름}} 자리에 들어갈 값. 모델이 보는 것은 이것이 전부다."""
    return {
        "track": result.track,
        "posting": posting_text(posting),
        "facts": facts_text(result.facts),
        "criteria": "\n".join(_criterion(c) for c in result.criteria.values())
        or "없음",
        "risks": "\n".join(
            f"{r.kind} · 근거 {', '.join(r.evidence_ids)} · {one_line(r.question)}"
            for r in result.risks
        )
        or "없음",
        "pay": "필요" if result.salary_status == "not_applicable" else "필요 없음",
    }


def problems(questions: list[Question], result: EvaluationResult) -> list[str]:
    """질문 목록이 평가 결과와 어긋나는 곳. 비어 있으면 통과."""
    known = {f.id for f in result.facts}
    status = {c: r.status for c, r in result.criteria.items()}
    found: list[str] = []
    for n, q in enumerate(questions, 1):
        if set(q.evidence_ids) - known:
            found.append(f"질문 {n}: 장부에 없는 사실 ID 를 가리킨다")
        if q.source in OPEN and status.get(q.criterion_id) != q.source:
            found.append(f"질문 {n}: 상태가 {q.source} 인 기준의 질문이 아니다")
        if q.source == "희망 기본급" and result.salary_status != "not_applicable":
            found.append(f"질문 {n}: 희망 기본급 확인이 필요하지 않다")
    asked = {q.criterion_id for q in questions if q.source in OPEN}
    found += [
        f"{c}: 상태가 {s} 인데 질문이 없다"
        for c, s in status.items()
        if s in OPEN and c not in asked
    ]
    return found


class QuestionDrafter:
    """예상 면접 질문을 쓴다. QuestionWriter 자리에 들어간다."""

    def __init__(
        self, prompt_name: str, prompts: PromptProvider, model: BaseChatModel
    ) -> None:
        self._prompt_name = prompt_name
        self._prompts = prompts
        self._model = model.with_structured_output(Sheet)

    async def write(self, result: EvaluationResult, posting: Posting) -> list[Question]:
        prompt = self._prompts.get(self._prompt_name)
        sheet = await ask(self._model, prompt, variables(result, posting), Sheet)
        # ponytail: 다시 부를 때 무엇이 틀렸는지 모델에 알려 주지 않는다 (계약에 그 자리가 없다).
        # 같은 실수가 되풀이되면 QuestionWriter.write 에 issues 를 더한다 (양쪽 리뷰 필요).
        if found := problems(sheet.questions, result):
            raise ValueError("; ".join(found))
        return sheet.questions


__all__ = ["OPEN", "QuestionDrafter", "Sheet", "problems", "variables"]
