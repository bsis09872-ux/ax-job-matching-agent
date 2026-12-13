"""judges.py — 평가자 (Tech Lead · HR Agent) 를 EvaluatorAgent 로 구현한다 (WBS 3.3).

Judge 하나가 평가자 한 사람이다. 평가 요청 (EvaluationRequest) 을 프롬프트 변수로 풀고, 관리되는 프롬프트
(PromptProvider — Langfuse) 를 채워 모델에 구조화 출력으로 묻고, 답을 EvaluatorOutput 으로 돌려준다.

여기서 하지 않는 것: 출력 검증 (output_issues) · 다시 묻기 · 재평가 병합 · SystemIssue. 합의 그래프
(graph/consensus.evaluate) 가 한다. 프롬프트 원문과 등급 설명도 여기 없다 — Langfuse 에만 있다.
모델이 보는 것은 variables() 가 만든 값이 전부다.
"""

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from job_matching.application.contracts import EvaluationRequest
from job_matching.application.ports import PromptProvider
from job_matching.domain.state import (
    CRITERIA,
    Challenge,
    CriterionEval,
    Evaluator,
    EvaluatorOutput,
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


def _line(text: str) -> str:
    """서류에서 온 글을 한 줄로 (줄바꿈 · 겹친 공백 → 한 칸)."""
    return " ".join(text.split())


def _names(ids: list[str]) -> str:
    return ", ".join(f"{c} {CRITERIA[c]}" for c in ids) or "없음"


def variables(request: EvaluationRequest) -> dict[str, str]:
    """프롬프트의 {{이름}} 자리에 들어갈 값. 모델이 보는 것은 이것이 전부다."""
    owned = set(request.owned)
    now = request.focus or list(CRITERIA)
    return {
        "track": request.track,
        "round": str(request.round),
        "posting": "\n".join(
            f"{r.id} · {r.kind}: {_line(r.text)}" for r in request.posting.requirements
        ),
        "facts": "\n".join(
            f"{f.id} · {f.source} · {f.kind} · 기준 {', '.join(f.links) or '없음'}"
            f" · {_line(f.claim)} — 원문: {_line(f.quote)}"
            for f in request.ledger.facts
        )
        or "없음",
        "grade_now": _names([c for c in now if c in owned]),
        "challenge_now": _names([c for c in now if c not in owned]),
        "reviews": "\n".join(
            f"{r.criterion_id} · {r.kind}: {_line(r.note)}"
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
        filled = prompt.render(**variables(request))
        messages = (
            [{"role": "user", "content": filled}] if isinstance(filled, str) else filled
        )
        answer = self._answer.model_validate(await self._model.ainvoke(messages))
        return EvaluatorOutput(
            evaluator=self.who, round=request.round, **answer.model_dump()
        )


__all__ = ["ANSWERS", "Answer", "HRAnswer", "Judge", "variables"]
