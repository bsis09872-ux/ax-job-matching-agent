"""extraction.py — 근거 추출 (WBS 3.2): 마스킹된 서류 하나에서 사실을 뽑아 근거 장부에 올릴 모양으로.

FactExtractor 는 EvidenceExtractor 계약을 구현한다. 관리되는 프롬프트 (PromptProvider — Langfuse) 를
채워 모델에 구조화 출력으로 묻고, 답을 Extraction 으로 돌려준다. 평가자 (judges.py) 와 같은 방식이다.

코드가 정하는 것 (모델에 맡기지 않는다):
- 사실 ID: 이미 쓴 ID (known_fact_ids) 다음 번호부터 F{n}. 모델은 ID 를 만들지 않는다.
- 사실의 서류 (source): 요청한 서류의 종류.
- 희망 연봉이 가리키는 사실: 모델이 고른 사실 번호를 새 ID 로 옮긴다.

여기서 하지 않는 것: 인용이 원문에 있는지 · ID 중복 검사 (Ledger 가 만들어지는 순간 한다), 다시 묻기
(graph/applicant.py 가 feedback 을 붙여 다시 부른다). 프롬프트 원문은 Langfuse 에만 있다.
모델이 보는 것은 variables() 가 만든 값이 전부다 — 지원자 이름은 Application 에만 있고 넘기지 않는다.
"""

import re
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from job_matching.application.contracts import Extraction, ExtractionRequest
from job_matching.application.graph.judges import ask, posting_text
from job_matching.application.ports import PromptProvider
from job_matching.domain.state import CRITERIA, CriterionId, Fact, FactKind, PayAsk

_FACT_ID = re.compile(r"^F(\d+)$")


class FactDraft(BaseModel):
    """모델이 채우는 사실 한 줄. ID 와 서류는 코드가 붙인다."""

    kind: FactKind
    claim: str
    quote: str = Field(min_length=1)  # 서류의 구절을 글자 그대로
    links: list[CriterionId] = []


class PayDraft(BaseModel):
    amount: int | None = None  # 만원
    basis: Literal["기본급", "총보상", "불분명", "없음"] = "없음"
    fact: int | None = Field(default=None, ge=1)  # 이 답의 facts 에서 몇 번째 (1부터)


class ExtractionAnswer(BaseModel):
    facts: list[FactDraft]
    years_of_exp: float | None = Field(default=None, ge=0)
    desired_pay: PayDraft = PayDraft()


def next_fact_number(known: list[str]) -> int:
    numbers = [int(m.group(1)) for k in known if (m := _FACT_ID.match(k))]
    return max(numbers, default=0) + 1


def variables(request: ExtractionRequest) -> dict[str, str]:
    """프롬프트의 {{이름}} 자리에 들어갈 값."""
    return {
        "posting": posting_text(request.posting),
        "criteria": "\n".join(f"{c} · {name}" for c, name in CRITERIA.items()),
        "document_kind": request.document.kind,
        "document": request.document.text,
        "known_fact_ids": ", ".join(request.known_fact_ids) or "없음",
        "feedback": "\n".join(request.feedback) or "없음",
    }


def to_extraction(answer: ExtractionAnswer, request: ExtractionRequest) -> Extraction:
    start = next_fact_number(request.known_fact_ids)
    facts = [
        Fact(
            id=f"F{start + i}",
            source=request.document.kind,
            kind=d.kind,
            claim=d.claim,
            quote=d.quote,
            links=list(dict.fromkeys(d.links)),
        )
        for i, d in enumerate(answer.facts)
    ]
    pay = answer.desired_pay
    fact_id = (
        facts[pay.fact - 1].id
        if pay.fact is not None and pay.fact <= len(facts)
        else None
    )
    return Extraction(
        facts=facts,
        years_of_exp=answer.years_of_exp,
        desired_pay=PayAsk(amount=pay.amount, basis=pay.basis, fact_id=fact_id),
    )


class FactExtractor:
    """EvidenceExtractor over a managed prompt and a chat model."""

    def __init__(
        self, prompt_name: str, prompts: PromptProvider, model: BaseChatModel
    ) -> None:
        self._prompt_name = prompt_name
        self._prompts = prompts
        self._model = model.with_structured_output(ExtractionAnswer)

    async def extract(self, request: ExtractionRequest) -> Extraction:
        prompt = self._prompts.get(self._prompt_name)
        answer = await ask(self._model, prompt, variables(request), ExtractionAnswer)
        return to_extraction(answer, request)
