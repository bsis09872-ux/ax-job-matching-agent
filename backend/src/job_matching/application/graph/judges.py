"""judges.py — 합의 그래프가 모델에 묻는 자리 둘: 평가자 (WBS 3.3) 와 충돌 검토 (WBS 3.7).

Judge 하나가 평가자 한 사람 (Tech Lead · HR Agent) 이다. 평가 요청 (EvaluationRequest) 을 프롬프트 변수로
풀고, 관리되는 프롬프트 (PromptProvider — Langfuse) 를 채워 모델에 구조화 출력으로 묻고, 답을
EvaluatorOutput 으로 돌려준다.

Reviewer 는 충돌 한 건을 읽고 소유자에게 넘길 글 (ConflictReview) 을 쓴다. 사실 충돌이면 Screening
프롬프트로 원문을 다시 대조하고, 해석 충돌이면 Chair 프롬프트로 쟁점을 정리한다. 등급은 매기지 않는다.

여기서 하지 않는 것: 출력 검증 (output_issues) · 다시 묻기 · 재평가 병합 · SystemIssue. 합의 그래프
(graph/consensus.py) 가 한다. 프롬프트 원문과 등급 설명도 여기 없다 — Langfuse 에만 있다.
모델이 보는 것은 variables() · review_variables() 가 만든 값이 전부다.
"""

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from pydantic import BaseModel, Field

from job_matching.application.contracts import ConflictReview, EvaluationRequest
from job_matching.application.ports import Prompt, PromptProvider
from job_matching.domain.state import (
    CRITERIA,
    Challenge,
    CriterionEval,
    Disagreement,
    Evaluator,
    EvaluatorOutput,
    Fact,
    Ledger,
    Posting,
    Risk,
)


class Answer(BaseModel):
    """모델이 채우는 답안. 평가자 이름과 회차는 코드가 붙인다."""

    # ponytail: 약속 코드의 모델을 구조화 출력의 스키마로 바로 쓴다. 제공자의 엄격 모드가 기본값이 있는 칸이나
    # Literal[1, 2, 3, 4] 를 받지 않으면, 모델에 넘기는 모양만 여기에 따로 두고 옮긴다 (실제 모델로 확인 전).
    evals: list[CriterionEval]
    challenges: list[Challenge] = []


class HRAnswer(Answer):
    """HR Agent 의 답안. 추론된 위험은 HR Agent 만 적는다."""

    risks: list[Risk] = []


ANSWERS: dict[Evaluator, type[Answer]] = {"Tech Lead": Answer, "HR Agent": HRAnswer}


def one_line(text: str) -> str:
    """서류에서 온 글을 한 줄로 (줄바꿈 · 겹친 공백 → 한 칸)."""
    return " ".join(text.split())


def _names(ids: list[str]) -> str:
    return ", ".join(f"{c} {CRITERIA[c]}" for c in ids) or "없음"


def posting_text(posting: Posting) -> str:
    """공고의 요건을 한 줄에 하나씩."""
    return "\n".join(
        f"{r.id} · {r.kind}: {one_line(r.text)}" for r in posting.requirements
    )


def facts_text(facts: list[Fact]) -> str:
    """근거 장부의 사실을 한 줄에 하나씩 (ID · 서류 · 종류 · 기준 · 사실 — 원문 구절)."""
    return (
        "\n".join(
            f"{f.id} · {f.source} · {f.kind} · 기준 {', '.join(f.links) or '없음'}"
            f" · {one_line(f.claim)} — 원문: {one_line(f.quote)}"
            for f in facts
        )
        or "없음"
    )


async def ask[T: BaseModel](
    model: Runnable, prompt: Prompt, values: dict[str, str], answer: type[T]
) -> T:
    """프롬프트를 채워 모델에 묻고, 답을 answer 모양으로 받는다."""
    filled = prompt.render(**values)
    messages = (
        [{"role": "user", "content": filled}] if isinstance(filled, str) else filled
    )
    return answer.model_validate(await model.ainvoke(messages))


def variables(request: EvaluationRequest) -> dict[str, str]:
    """프롬프트의 {{이름}} 자리에 들어갈 값. 모델이 보는 것은 이것이 전부다."""
    owned = set(request.owned)
    now = request.focus or list(CRITERIA)
    return {
        "track": request.track,
        "round": str(request.round),
        "posting": posting_text(request.posting),
        "facts": facts_text(request.ledger.facts),
        "grade_now": _names([c for c in now if c in owned]),
        "challenge_now": _names([c for c in now if c not in owned]),
        "reviews": "\n".join(
            f"{r.criterion_id} · {r.kind}: {one_line(r.note)}"
            f" (근거 {', '.join(r.evidence_ids) or '없음'})"
            for r in request.reviews
        )
        or "없음",
        "issues": "\n".join(request.issues) or "없음",
    }


class Judge:
    """평가자 한 사람. EvaluatorAgent 자리에 들어간다."""

    def __init__(
        self,
        who: Evaluator,
        prompt_name: str,
        prompts: PromptProvider,
        model: BaseChatModel,
    ) -> None:
        self.who = who
        self._prompt_name = prompt_name
        self._prompts = prompts
        self._answer = ANSWERS[who]
        self._model = model.with_structured_output(self._answer)

    async def evaluate(self, request: EvaluationRequest) -> EvaluatorOutput:
        # ponytail: get 은 동기 호출이다 (SDK 가 캐시한다). 이벤트 루프를 막는 것이 보이면 asyncio.to_thread 로 옮긴다.
        prompt = self._prompts.get(self._prompt_name)
        answer = await ask(self._model, prompt, variables(request), self._answer)
        return EvaluatorOutput(
            evaluator=self.who, round=request.round, **answer.model_dump()
        )


# ── 충돌 검토: Screening · Chair (WBS 3.7) ──────────────
class Note(BaseModel):
    """모델이 채우는 검토 글. 기준과 충돌 종류는 코드가 붙인다."""

    note: str = Field(min_length=1)
    evidence_ids: list[str] = []


def review_variables(disagreement: Disagreement, ledger: Ledger) -> dict[str, str]:
    """Screening · Chair 프롬프트의 {{이름}} 자리에 들어갈 값."""
    # ponytail: 이의의 주장 문장 (Challenge.claim) 은 넘기지 못한다 — 계약이 이견 기록과 장부만 준다.
    # Chair 의 쟁점이 흐릿하게 나오면 Disagreement 에 주장을 싣도록 계약을 고친다 (양쪽 리뷰 필요).
    disputed = [f for f in ledger.facts if f.id in disagreement.evidence_ids]
    return {
        "criterion": _names([disagreement.criterion_id]),
        "disputed": facts_text(disputed),
        "facts": facts_text(ledger.facts),
    }


class Reviewer:
    """Screening (사실 충돌) 과 Chair (해석 충돌). ConflictReviewer 자리에 들어간다."""

    def __init__(
        self,
        screening_prompt: str,
        chair_prompt: str,
        prompts: PromptProvider,
        model: BaseChatModel,
    ) -> None:
        self._prompt_names = {"사실 충돌": screening_prompt, "해석 충돌": chair_prompt}
        self._prompts = prompts
        self._model = model.with_structured_output(Note)

    async def review(
        self, disagreement: Disagreement, ledger: Ledger
    ) -> ConflictReview:
        prompt = self._prompts.get(self._prompt_names[disagreement.kind])
        note = await ask(
            self._model, prompt, review_variables(disagreement, ledger), Note
        )
        if set(note.evidence_ids) - {f.id for f in ledger.facts}:
            raise ValueError("검토 글이 장부에 없는 사실 ID 를 가리킨다")
        return ConflictReview(
            criterion_id=disagreement.criterion_id,
            kind=disagreement.kind,
            **note.model_dump(),
        )


__all__ = [
    "ANSWERS",
    "Answer",
    "HRAnswer",
    "Judge",
    "Note",
    "Reviewer",
    "ask",
    "facts_text",
    "one_line",
    "posting_text",
    "review_variables",
    "variables",
]
