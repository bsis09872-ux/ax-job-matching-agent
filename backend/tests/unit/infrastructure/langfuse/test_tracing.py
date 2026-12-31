"""Langfuse run tracing sends metadata only.

The real SDK client and callback handler run against an in-memory span
exporter, so the test sees exactly what would have been sent. No network.
"""

import json
from types import MappingProxyType
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langfuse import Langfuse
from langfuse._client.resource_manager import LangfuseResourceManager
from langfuse.types import MaskOtelSpansParams, OtelSpanData, OtelSpanIdentifier
from langgraph.graph import END, START, StateGraph
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from typing_extensions import TypedDict

from job_matching.application.tracing import NO_TRACING, TraceRun, with_tracing
from job_matching.infrastructure.langfuse.client import (
    langfuse_run_tracer,
    private_langfuse_client,
)
from job_matching.infrastructure.langfuse.tracing import (
    PrivateCallbackHandler,
    restrict_export,
    scrub,
)
from job_matching.shared.errors import ConfigurationError

# Fake applicant content. None of it may appear in anything exported.
NAME = "홍길동"
PHONE = "010-0000-1234"
DOCUMENT = f"{NAME} 이력서 본문 — 연락처 {PHONE}"
ANSWER = f"{NAME} 지원자는 C1 기준을 충족한다"
SECRETS = (NAME, PHONE, "이력서 본문", "기준을 충족")

RUN = TraceRun(
    use_case="start_batch",
    posting_id="posting-1",
    batch_id="b1",
    thread_id="batch:posting-1:b1",
)


@pytest.fixture
def langfuse_env(monkeypatch):
    LangfuseResourceManager.reset()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://langfuse.invalid")
    monkeypatch.setenv("LANGFUSE_MEDIA_UPLOAD_ENABLED", "false")
    monkeypatch.delenv("LANGFUSE_TRACING_ENABLED", raising=False)
    yield monkeypatch
    LangfuseResourceManager.reset()


@pytest.fixture
def captured(langfuse_env):
    exporter = InMemorySpanExporter()
    client = private_langfuse_client(
        tracing=True, tracer_provider=TracerProvider(), span_exporter=exporter
    )
    return langfuse_run_tracer(client), exporter


class FakeChatModel(BaseChatModel):
    """Answers with applicant text and reports token usage and a model name."""

    @property
    def _llm_type(self) -> str:
        return "fake-chat"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"model_name": "gpt-offline-test"}

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = AIMessage(
            content=ANSWER,
            usage_metadata={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
            response_metadata={"model_name": "gpt-offline-test"},
        )
        return ChatResult(
            generations=[ChatGeneration(message=message)],
            llm_output={"model_name": "gpt-offline-test"},
        )


class State(TypedDict, total=False):
    document: str
    answer: str
    fail: bool


def graph():
    model = FakeChatModel()

    async def evaluate(state: State) -> dict:
        reply = await model.ainvoke([{"role": "user", "content": state["document"]}])
        return {"answer": reply.content}

    def check(state: State) -> dict:
        if state.get("fail"):
            raise ValueError(f"output check failed for {DOCUMENT}")
        return {}

    g = StateGraph(State)
    g.add_node("evaluate", evaluate)
    g.add_node("check", check)
    g.add_edge(START, "evaluate")
    g.add_edge("evaluate", "check")
    g.add_edge("check", END)
    return g.compile()


async def run(tracer, *, fail=False):
    config = with_tracing(
        {"configurable": {"thread_id": RUN.thread_id}}, tracer.run_config(RUN)
    )
    try:
        return await graph().ainvoke({"document": DOCUMENT, "fail": fail}, config)
    finally:
        tracer.flush()


def everything_sent(spans) -> str:
    parts = []
    for span in spans:
        parts.append(span.name)
        parts.extend(f"{k}={v}" for k, v in (span.attributes or {}).items())
        parts.append(str(span.status.description))
        for event in span.events:
            parts.append(event.name)
            parts.extend(f"{k}={v}" for k, v in (event.attributes or {}).items())
        parts.extend(f"{k}={v}" for k, v in span.resource.attributes.items())
    return "\n".join(parts)


def by_type(spans, kind):
    return [s for s in spans if s.attributes.get("langfuse.observation.type") == kind]


@pytest.mark.asyncio
async def test_successful_run_sends_usage_and_metadata_but_no_content(captured):
    tracer, exporter = captured
    out = await run(tracer)
    assert out["answer"] == ANSWER  # tracing does not change the result

    spans = exporter.get_finished_spans()
    assert spans
    sent = everything_sent(spans)
    for secret in SECRETS:
        assert secret not in sent
    for span in spans:
        assert "langfuse.observation.input" not in span.attributes
        assert "langfuse.observation.output" not in span.attributes

    [generation] = by_type(spans, "generation")
    usage = json.loads(generation.attributes["langfuse.observation.usage_details"])
    assert (usage["input"], usage["output"]) == (11, 7)
    assert generation.attributes["langfuse.observation.model.name"] == (
        "gpt-offline-test"
    )
    assert "langfuse.observation.cost_details" not in generation.attributes

    names = {s.name for s in spans}
    assert {"job-matching.start_batch", "evaluate", "check"} <= names
    root = next(s for s in spans if s.name == "job-matching.start_batch")
    assert root.attributes["session.id"] == RUN.thread_id
    assert root.attributes["langfuse.trace.name"] == "job-matching.start_batch"
    assert set(root.attributes["langfuse.trace.tags"]) == {
        "job-matching",
        "start_batch",
    }
    node = next(s for s in spans if s.name == "evaluate")
    meta = "langfuse.observation.metadata."
    assert json.loads(node.attributes[meta + "batch_id"]) == "b1"
    assert json.loads(node.attributes[meta + "langgraph_node"]) == "evaluate"


@pytest.mark.asyncio
async def test_failed_node_sends_the_error_type_not_the_message(captured):
    tracer, exporter = captured
    with pytest.raises(ValueError):
        await run(tracer, fail=True)

    spans = exporter.get_finished_spans()
    sent = everything_sent(spans)
    for secret in (*SECRETS, "output check failed"):
        assert secret not in sent
    failed = next(s for s in spans if s.name == "check")
    assert failed.attributes["langfuse.observation.level"] == "ERROR"
    assert failed.attributes["langfuse.observation.status_message"] == "ValueError"
    assert failed.status.description in (None, "ValueError")


def test_tool_error_text_is_replaced(monkeypatch):
    from langchain_core.messages import ToolMessage

    seen = {}

    def parent_on_tool_end(self, output, **kwargs):
        seen["content"] = output.content

    monkeypatch.setattr(
        PrivateCallbackHandler.__mro__[1], "on_tool_end", parent_on_tool_end
    )
    handler = PrivateCallbackHandler.__new__(PrivateCallbackHandler)
    handler.on_tool_end(
        ToolMessage(content=DOCUMENT, tool_call_id="t", status="error"),
        run_id=None,
    )
    assert seen["content"] == "ToolError"


def test_scrub_keeps_only_allowlisted_scalar_metadata():
    assert scrub(data=DOCUMENT) is None
    assert scrub(data=[{"role": "user", "content": DOCUMENT}]) is None
    assert scrub(data={"messages": [DOCUMENT], "document": DOCUMENT}) is None
    assert scrub(
        data={
            "batch_id": "b1",
            "langgraph_node": "evaluate",
            "langgraph_step": 2,
            "name": NAME,
            "posting_id": ["not", "scalar"],
            "use_case": "x" * 500,
        }
    ) == {"batch_id": "b1", "langgraph_node": "evaluate", "langgraph_step": 2}


def span_data(attributes: dict) -> tuple[OtelSpanIdentifier, OtelSpanData]:
    ident = OtelSpanIdentifier(trace_id="0" * 31 + "1", span_id="0" * 15 + "1")
    return ident, OtelSpanData(
        trace_id=ident.trace_id,
        span_id=ident.span_id,
        parent_span_id=None,
        name="evaluate",
        instrumentation_scope_name="langfuse-sdk",
        instrumentation_scope_version=None,
        attributes=MappingProxyType(attributes),
        resource_attributes=MappingProxyType({}),
    )


def test_export_hook_deletes_everything_off_the_allowlist():
    ident, span = span_data(
        {
            "langfuse.observation.type": "generation",
            "langfuse.observation.input": json.dumps(DOCUMENT),
            "langfuse.observation.output": json.dumps(ANSWER),
            "langfuse.observation.status_message": f"failed: {DOCUMENT}",
            "langfuse.observation.metadata.batch_id": '"b1"',
            "langfuse.observation.metadata.name": json.dumps(NAME),
            "langfuse.trace.metadata.document": json.dumps(DOCUMENT),
            "langfuse.observation.usage_details": '{"input": 1}',
            "gen_ai.prompt.0.content": DOCUMENT,
            "user.id": NAME,
        }
    )
    result = restrict_export(params=MaskOtelSpansParams(spans={ident: span}))
    assert set(result.span_patches[ident].delete_attributes) == {
        "langfuse.observation.input",
        "langfuse.observation.output",
        "langfuse.observation.status_message",
        "langfuse.observation.metadata.name",
        "langfuse.trace.metadata.document",
        "gen_ai.prompt.0.content",
        "user.id",
    }


def test_export_hook_keeps_an_error_type_status():
    ident, span = span_data({"langfuse.observation.status_message": "RetryExhausted"})
    result = restrict_export(params=MaskOtelSpansParams(spans={ident: span}))
    assert ident not in result.span_patches


def test_no_tracing_adds_nothing():
    assert NO_TRACING.run_config(RUN) == {}
    assert NO_TRACING.flush() is None


def test_tracing_requires_media_upload_off(langfuse_env):
    langfuse_env.delenv("LANGFUSE_MEDIA_UPLOAD_ENABLED")
    with pytest.raises(ConfigurationError, match="LANGFUSE_MEDIA_UPLOAD_ENABLED"):
        private_langfuse_client(tracing=True, tracer_provider=TracerProvider())


def test_tracing_requires_credentials(langfuse_env):
    langfuse_env.delenv("LANGFUSE_PUBLIC_KEY")
    client = private_langfuse_client(tracing=True, tracer_provider=TracerProvider())
    with pytest.raises(ConfigurationError, match="LANGFUSE_PUBLIC_KEY"):
        langfuse_run_tracer(client)


def test_tracing_switched_off_by_the_sdk_variable_is_an_error(langfuse_env):
    langfuse_env.setenv("LANGFUSE_TRACING_ENABLED", "false")
    client = private_langfuse_client(tracing=True, tracer_provider=TracerProvider())
    with pytest.raises(ConfigurationError, match="tracing off"):
        langfuse_run_tracer(client)


def test_prompt_only_client_cannot_trace(langfuse_env):
    client = private_langfuse_client(tracing=False)
    with pytest.raises(ConfigurationError, match="tracing off"):
        langfuse_run_tracer(client)


def test_a_client_built_earlier_without_hooks_is_refused(langfuse_env):
    Langfuse(tracer_provider=TracerProvider())  # e.g. an unguarded prompt client
    client = private_langfuse_client(tracing=True, tracer_provider=TracerProvider())
    with pytest.raises(ConfigurationError, match="privacy hooks"):
        langfuse_run_tracer(client)
