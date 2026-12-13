"""ConditionalExplorer over the real DeepAgentEvidenceExplorer, offline.

- LangChain ``create_agent`` (core dependency) with a scripted model: always runs.
- The Deep Agents SDK factory: skipped without the ``deep-agents`` extra.
All values are synthetic test values, not policy.
"""

import deep_agent_support as s
import pytest
from langchain.agents import create_agent

from job_matching.application.deep_agent import ExplorationStatus
from job_matching.application.evidence_exploration import (
    ConditionalExplorer,
    Decision,
    ExplorationCase,
    ExplorationSettings,
)
from job_matching.infrastructure.deep_agents.explorer import DeepAgentEvidenceExplorer

pytestmark = pytest.mark.asyncio

GOOD = {
    "document_ref": s.RESUME,
    "quote": "가상회사에서 데이터 파이프라인을 2년간 운영했다.",
    "claim": "데이터 파이프라인 운영 경험 2년",
}
FABRICATED = {
    "document_ref": s.RESUME,
    "quote": "가상회사에서 10년간 조직을 이끌었다.",
    "claim": "조직 리더 경험",
}
SETTINGS = ExplorationSettings(
    eligible_criteria=frozenset({"C1"}),
    triggers=frozenset({"정보 부족"}),
    max_linked_facts=0,
    max_calls_per_applicant=1,
    max_calls_per_batch=1,
    max_batch_tokens=1_000,
    call_timeout_seconds=5.0,
    budget=s.budget(),
)
CASE = ExplorationCase(
    application_id=s.APP,
    criterion_id="C1",
    trigger="정보 부족",
    issue="합성 쟁점",
    allowed_documents=frozenset({s.RESUME, s.PORTFOLIO}),
)


def langchain_factory(model):
    def build(spec):
        return create_agent(
            model,
            tools=list(spec.tools),
            system_prompt=spec.system_prompt,
            middleware=list(spec.middleware),
            response_format=spec.response_format,
        )

    return build


def service(factory) -> ConditionalExplorer:
    explorer = DeepAgentEvidenceExplorer(
        documents=s.FakeDocuments(),
        prompts=s.FakePrompts(),
        prompt_name="synthetic-explorer",
        agent_factory=factory,
    )
    return ConditionalExplorer(explorer, SETTINGS)


async def run(factory):
    conditional = service(factory)
    quota = conditional.new_quota()
    first = await conditional.explore_if_needed(CASE, s.FakeDocuments(), quota)
    second = await conditional.explore_if_needed(CASE, s.FakeDocuments(), quota)
    return first, second


async def test_langchain_agent_found_evidence_is_kept_and_limit_applies():
    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME})),
            s.answer(GOOD, FABRICATED),
        ]
    )
    first, second = await run(langchain_factory(model))
    assert first.status is ExplorationStatus.FOUND
    assert [e.quote for e in first.evidence] == [GOOD["quote"]]
    assert first.tokens == 20
    assert second.decision is Decision.APPLICANT_LIMIT
    assert not second.called


async def test_sdk_agent_through_the_conditional_service():
    pytest.importorskip("deepagents")
    from job_matching.infrastructure.deep_agents.sdk import deep_agent_factory

    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME})),
            s.answer(GOOD),
        ]
    )
    first, second = await run(deep_agent_factory(model))
    assert first.status is ExplorationStatus.FOUND
    assert [e.quote for e in first.evidence] == [GOOD["quote"]]
    assert first.rejected == 0
    assert second.decision is Decision.APPLICANT_LIMIT
