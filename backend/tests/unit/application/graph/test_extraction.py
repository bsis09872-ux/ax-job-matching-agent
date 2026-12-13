"""Fact extraction over a managed prompt and a fake model (no provider call)."""

import asyncio

import graph_support as s
import pytest
from pydantic import ValidationError

from job_matching.application.contracts import ExtractionRequest
from job_matching.application.graph.extraction import (
    ExtractionAnswer,
    FactExtractor,
    next_fact_number,
    variables,
)
from job_matching.application.ports import Prompt
from job_matching.domain.state import Document, Posting

TEMPLATE = (
    "{{posting}}|{{criteria}}|{{document_kind}}|{{document}}|"
    "{{known_fact_ids}}|{{feedback}}"
)


class Prompts:
    def __init__(self):
        self.asked = []

    def get(self, name: str) -> Prompt:
        self.asked.append(name)
        return Prompt(name=name, version=2, template=TEMPLATE)


class Model:
    """Fake chat model: with_structured_output returns a runnable with a fixed answer."""

    def __init__(self, answer: dict):
        self.answer, self.schema, self.messages = answer, None, None

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    async def ainvoke(self, messages):
        self.messages = messages
        return self.answer


def posting() -> Posting:
    return s.bundle().posting


def request(kind="이력서", known=(), feedback=()) -> ExtractionRequest:
    return ExtractionRequest(
        application_id="A1",
        document=Document(kind=kind, text="[이름]\n예시 회사 3년 백엔드", masked=True),
        posting=posting(),
        known_fact_ids=list(known),
        feedback=list(feedback),
    )


ANSWER = {
    "facts": [
        {
            "kind": "경력",
            "claim": "백엔드 3년",
            "quote": "예시 회사 3년 백엔드",
            "links": ["C1", "C1", "C2"],
        },
        {"kind": "희망 연봉", "claim": "희망 기본급", "quote": "희망 5000"},
    ],
    "years_of_exp": 3,
    "desired_pay": {"amount": 5000, "basis": "기본급", "fact": 2},
}


def test_ids_source_and_pay_link_are_set_by_code():
    model, prompts = Model(ANSWER), Prompts()
    extractor = FactExtractor("fake-extraction", prompts, model)
    out = asyncio.run(extractor.extract(request("포트폴리오", known=["F1", "F7"])))
    assert [f.id for f in out.facts] == ["F8", "F9"]
    assert {f.source for f in out.facts} == {"포트폴리오"}
    assert out.facts[0].links == ["C1", "C2"]
    assert out.desired_pay.fact_id == "F9" and out.desired_pay.usable
    assert out.years_of_exp == 3
    assert prompts.asked == ["fake-extraction"]
    assert model.schema is ExtractionAnswer


def test_the_model_sees_masked_text_feedback_and_known_ids_only():
    model = Model(ANSWER)
    req = request(known=["F1"], feedback=["인용 불일치: ['F2']"])
    asyncio.run(FactExtractor("p", Prompts(), model).extract(req))
    sent = model.messages[0]["content"]
    assert "[이름]" in sent and "F1" in sent and "인용 불일치" in sent
    assert "C1 · " in sent


def test_out_of_range_pay_reference_is_dropped():
    answer = {**ANSWER, "desired_pay": {"amount": 1, "basis": "기본급", "fact": 9}}
    out = asyncio.run(FactExtractor("p", Prompts(), Model(answer)).extract(request()))
    assert out.desired_pay.fact_id is None


def test_malformed_answer_is_a_validation_error_for_the_graph_to_retry():
    bad = {"facts": [{"kind": "학력", "claim": "x", "quote": "x"}]}
    with pytest.raises(ValidationError):
        asyncio.run(FactExtractor("p", Prompts(), Model(bad)).extract(request()))


def test_variables_and_numbering():
    assert next_fact_number([]) == 1
    assert next_fact_number(["F2", "X9", "F10"]) == 11
    v = variables(request())
    assert v["known_fact_ids"] == "없음" and v["feedback"] == "없음"
    assert v["document_kind"] == "이력서"
