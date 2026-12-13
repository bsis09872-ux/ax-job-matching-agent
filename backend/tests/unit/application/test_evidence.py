"""Synthetic managed prompts and model responses, with the real applicant node."""

from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.language_models import BaseChatModel
from pydantic import ValidationError

from job_matching.application.contracts import EvidenceExtractor, ExtractionRequest
from job_matching.application.evidence import ExtractionAnswer, FactExtractor
from job_matching.application.graph.applicant import build_applicant_graph
from job_matching.application.graph.runtime import GraphDeps, GraphSettings, Retry
from job_matching.application.ports import Prompt, PromptProvider
from job_matching.domain.state import Application, Document, Ledger, Posting, add_facts

pytestmark = pytest.mark.asyncio
TEXT = "테스트 자동화\n희망 기본급 5000만원"
TEMPLATE = "{{posting}}|{{criteria}}|{{document_kind}}|{{document}}|{{known_fact_ids}}|{{feedback}}"
FACT = dict(
    kind="프로젝트", claim="테스트 자동화", quote="테스트 자동화", links=["C4", "C4"]
)


def request(kind="이력서", masked=True):
    return ExtractionRequest(
        application_id="private-id",
        document=Document(kind=kind, masked=masked, text=TEXT),
        posting=Posting(id="job", version="demo", role="FDE", requirements=[]),
    )


def setup_model(*responses, chat=False):
    provider = Mock(spec=PromptProvider)
    template = ({"role": "user", "content": TEMPLATE},) if chat else TEMPLATE
    provider.get.return_value = Prompt("fixture", 1, template)
    model = Mock(spec=BaseChatModel)
    invoke = AsyncMock(side_effect=responses)
    model.with_structured_output.return_value.ainvoke = invoke
    extractor: EvidenceExtractor = FactExtractor("fixture", provider, model)
    model.with_structured_output.assert_called_once_with(ExtractionAnswer)
    return extractor, provider, invoke


@pytest.mark.parametrize("chat", [True, False])
async def test_structured_extraction(chat):
    req = request()
    answer = dict(
        facts=[
            FACT,
            dict(kind="희망 연봉", claim="기본급", quote="희망 기본급 5000만원"),
        ],
        years_of_exp=2.5,
        desired_pay=dict(amount=5000, basis="기본급", fact=2),
    )
    extractor, provider, invoke = setup_model(answer, chat=chat)
    result = await extractor.extract(req)
    provider.get.assert_called_once_with("fixture")
    message = invoke.await_args.args[0][0]
    assert message["role"] == "user" and TEXT in message["content"]
    assert req.application_id not in message["content"]
    assert result.years_of_exp == 2.5
    assert result.desired_pay.usable and result.desired_pay.fact_id == "F2"
    assert result.facts[0].links == ["C4"]
    Ledger(documents=[req.document], facts=result.facts, min_text_chars=1)


async def test_portfolio_appends_after_sparse_ids():
    resume = request()
    portfolio = request("포트폴리오").model_copy(
        update={"known_fact_ids": ["F8", "external", "F2"]}
    )
    extractor, _, invoke = setup_model(
        dict(facts=[dict(FACT, id="F2", source="이력서")])
    )
    result = await extractor.extract(portfolio)
    assert "F8, external, F2" in invoke.await_args.args[0][0]["content"]
    old = Ledger(
        documents=[resume.document], facts=[dict(FACT, id="F8")], min_text_chars=1
    )
    updated = add_facts(old, portfolio.document, result.facts)
    assert [(f.id, f.source) for f in updated.facts] == [
        ("F8", "이력서"),
        ("F9", "포트폴리오"),
    ]


async def test_mask_guard_runs_before_prompt_lookup():
    extractor, provider, invoke = setup_model()
    with pytest.raises(ValueError, match="masked"):
        await extractor.extract(request(masked=False))
    provider.get.assert_not_called()
    invoke.assert_not_awaited()


@pytest.mark.parametrize(
    "invalid",
    [
        dict(facts=[dict(FACT, quote="   ")]),
        dict(facts=[dict(FACT, links=["bad"])]),
        dict(facts=[], years_of_exp=-1),
        dict(facts=[FACT], desired_pay=dict(amount=5000, basis="기본급", fact=1)),
        dict(facts=[], desired_pay=dict(fact=2)),
    ],
)
async def test_bad_model_output(invalid):
    extractor, _, invoke = setup_model(invalid)
    with pytest.raises(ValidationError):
        await extractor.extract(request())
    assert invoke.await_count == 1


async def extract_node(extractor):
    deps = Mock(spec=GraphDeps, extractor=extractor, sleep=AsyncMock())
    settings = GraphSettings(
        io_retry=Retry(1), llm_retry=Retry(2), output_fix_attempts=1, model_name="fake"
    )
    graph = build_applicant_graph(deps, settings)
    req = request()
    state = dict(
        application=Application(
            id=req.application_id, name="가상", track="신입", resume_ref="file"
        ),
        posting=req.posting,
        ledger=Ledger(documents=[req.document], min_text_chars=1),
    )
    return await graph.get_graph().nodes["extract"].data.ainvoke(state)


async def test_graph_retries_transport_then_repairs_bad_quote():
    bad = dict(facts=[dict(FACT, quote="없는 문장")])
    extractor, _, invoke = setup_model(TimeoutError(), bad, dict(facts=[FACT]))
    result = await extract_node(extractor)
    assert result["ledger"].facts[0].quote == FACT["quote"]
    assert invoke.await_count == 3
    feedback = invoke.await_args.args[0][0]["content"]
    assert "인용 불일치" in feedback and "없는 문장" not in feedback


@pytest.mark.parametrize(
    "bad", [dict(facts=[dict(FACT, quote="없는 문장")]), dict(facts=[{}])]
)
async def test_graph_exhaustion_is_a_system_issue(bad):
    extractor, _, invoke = setup_model(bad, bad)
    result = await extract_node(extractor)
    assert invoke.await_count == 2
    assert result["system_issues"][0].stage == "근거 장부"
    assert "ledger" not in result
