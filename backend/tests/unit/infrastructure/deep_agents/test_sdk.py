"""Deep Agents SDK factory, offline with a scripted model.

Skipped when the optional extra is not installed (uv sync --extra deep-agents).
"""

import sys

import deep_agent_support as s
import pytest

from job_matching.application.deep_agent import ExplorationStatus
from job_matching.infrastructure.deep_agents import explorer as ex
from job_matching.infrastructure.deep_agents.explorer import DeepAgentEvidenceExplorer
from job_matching.infrastructure.deep_agents.sdk import INSTALL_HINT, deep_agent_factory

GOOD = {
    "document_ref": s.RESUME,
    "quote": "가상회사에서 데이터 파이프라인을 2년간 운영했다.",
    "claim": "데이터 파이프라인 운영 경험 2년",
}
SDK_TOOLS = {
    "write_todos",
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "glob",
    "grep",
    "execute",
    "task",
}


def test_missing_sdk_is_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "deepagents", None)
    with pytest.raises(RuntimeError, match="deep-agents"):
        deep_agent_factory(s.ScriptedModel(replies=[]))
    assert "uv sync" in INSTALL_HINT


async def explore(model, request=None):
    pytest.importorskip("deepagents")
    explorer = DeepAgentEvidenceExplorer(
        documents=s.FakeDocuments(),
        prompts=s.FakePrompts(),
        prompt_name="synthetic-explorer",
        agent_factory=deep_agent_factory(model),
    )
    return await explorer.explore(request or s.request())


@pytest.mark.asyncio
async def test_sdk_tools_are_hidden_and_documents_are_read():
    model = s.ScriptedModel(
        replies=[
            s.ai(("read_document", {"document_ref": s.RESUME})),
            s.answer(GOOD),
        ]
    )
    findings = await explore(model)
    assert findings.status is ExplorationStatus.FOUND
    assert [e.quote for e in findings.evidence] == [GOOD["quote"]]
    assert model.bound
    for names in model.bound:
        assert not SDK_TOOLS & set(names)
        assert set(names) <= ex.READ_ONLY_TOOLS | {"EvidenceProposal"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("write_file", {"file_path": "/x.txt", "content": "x"}),
        ("execute", {"command": "echo x"}),
        ("task", {"description": "x", "subagent_type": "general-purpose"}),
        ("ls", {"path": "/"}),
    ],
)
async def test_sdk_builtin_tool_calls_are_refused(tool, args):
    model = s.ScriptedModel(replies=[s.ai((tool, args)), s.answer(GOOD)])
    findings = await explore(model)
    assert findings.status is ExplorationStatus.FAILED
    assert findings.note == ex.NOTE_SCOPE
    assert findings.evidence == ()


@pytest.mark.asyncio
async def test_sdk_run_respects_the_step_limit():
    loop = [s.ai(("list_documents", {})) for _ in range(20)]
    request = s.request(budget=s.budget(max_steps=3))
    findings = await explore(s.ScriptedModel(replies=loop), request)
    assert findings.status is ExplorationStatus.BUDGET_EXHAUSTED
    assert findings.usage.steps == 3
