"""WBS 3.2. Translate structured model output into the graph's Extraction contract.

The applicant graph owns Ledger/add_facts validation, correction feedback and
transport retries. No model, prompt text or retry policy is configured here.
"""

import re
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, model_validator

from job_matching.application.contracts import Extraction, ExtractionRequest
from job_matching.application.graph.judges import ask, posting_text
from job_matching.application.ports import PromptProvider
from job_matching.domain.state import CRITERIA, CriterionId, Fact, FactKind, PayAsk


class FactDraft(BaseModel):
    """The caller assigns the source and stable ledger ID."""

    kind: FactKind
    claim: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    links: list[CriterionId] = Field(default_factory=list)

    @model_validator(mode="after")
    def non_blank(self):
        # Ledger normalizes whitespace before checking quote containment.
        if not self.quote.strip() or not self.claim.strip():
            raise ValueError("A fact requires a nonblank claim and quote")
        return self


class PayDraft(BaseModel):
    amount: int | None = None
    basis: Literal["기본급", "총보상", "불분명", "없음"] = "없음"
    fact: int | None = Field(default=None, ge=1, description="1-based index in facts")


class ExtractionAnswer(BaseModel):
    facts: list[FactDraft]
    years_of_exp: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    desired_pay: PayDraft = Field(default_factory=PayDraft)

    @model_validator(mode="after")
    def pay_reference(self):
        pay = self.desired_pay
        if pay.fact is None:
            if pay.amount is not None:
                raise ValueError("A pay amount requires a supporting fact")
        elif pay.fact > len(self.facts) or self.facts[pay.fact - 1].kind != "희망 연봉":
            raise ValueError("Invalid desired-pay fact reference")
        return self


def variables(request: ExtractionRequest) -> dict[str, str]:
    """Only masked document content and the extraction context reach the prompt."""
    if not request.document.masked:
        raise ValueError("Extraction requires a masked document")
    return {
        "posting": posting_text(request.posting),
        "criteria": "\n".join(f"{key} · {name}" for key, name in CRITERIA.items()),
        "document_kind": request.document.kind,
        "document": request.document.text,
        "known_fact_ids": ", ".join(request.known_fact_ids) or "없음",
        "feedback": "\n".join(request.feedback) or "없음",
    }


def to_extraction(answer: ExtractionAnswer, request: ExtractionRequest) -> Extraction:
    used = (
        int(m[1])
        for key in request.known_fact_ids
        if (m := re.fullmatch(r"F([0-9]+)", key))
    )
    start = max(used, default=0) + 1
    facts = [
        Fact(
            id=f"F{number}",
            source=request.document.kind,
            kind=draft.kind,
            claim=draft.claim,
            quote=draft.quote,
            links=list(dict.fromkeys(draft.links)),
        )
        for number, draft in enumerate(answer.facts, start)
    ]
    pay = answer.desired_pay
    return Extraction(
        facts=facts,
        years_of_exp=answer.years_of_exp,
        desired_pay=PayAsk(
            amount=pay.amount,
            basis=pay.basis,
            fact_id=facts[pay.fact - 1].id if pay.fact is not None else None,
        ),
    )


class FactExtractor:
    """EvidenceExtractor implementation with an injected chat model and provider."""

    def __init__(
        self, prompt_name: str, prompts: PromptProvider, model: BaseChatModel
    ) -> None:
        self._prompt_name = prompt_name
        self._prompts = prompts
        self._model = model.with_structured_output(ExtractionAnswer)

    async def extract(self, request: ExtractionRequest) -> Extraction:
        values = variables(request)
        prompt = self._prompts.get(self._prompt_name)
        answer = await ask(self._model, prompt, values, ExtractionAnswer)
        return to_extraction(answer, request)
