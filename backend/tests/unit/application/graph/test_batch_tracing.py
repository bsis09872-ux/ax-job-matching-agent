"""Use cases pass the tracer's config to each graph run and flush afterwards.

The last test runs the whole batch graph on synthetic applications with the
real Langfuse handler and an in-memory exporter: names, document text and
contact details must not be in anything that would be sent.
"""

from collections.abc import Mapping
from typing import Any

import graph_support as s
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langfuse._client.resource_manager import LangfuseResourceManager
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.tracing import TraceRun
from job_matching.application.use_cases.batch import (
    resume_batch,
    retry_publishing,
    start_batch,
)
from job_matching.infrastructure.langfuse.client import (
    langfuse_run_tracer,
    private_langfuse_client,
)

pytestmark = pytest.mark.asyncio

APPS = [s.application(i) for i in "AB"]


def world() -> s.World:
    w = s.World()
    w.documents.files |= {
        "A-resume": s.document(*s.STRONG),
        "B-resume": s.document(*s.STRONG[:5], "연차 3", "희망 기본급 5000"),
    }
    return w


class Nodes(BaseCallbackHandler):
    def __init__(self) -> None:
        self.metadata: list[dict] = []

    def on_chain_start(self, serialized, inputs, *, metadata=None, **kwargs):
        self.metadata.append(dict(metadata or {}))


class RecordingTracer:
    def __init__(self) -> None:
        self.runs: list[TraceRun] = []
        self.flushes = 0
        self.handler = Nodes()

    def run_config(self, run: TraceRun) -> Mapping[str, Any]:
        self.runs.append(run)
        return {"callbacks": [self.handler], "metadata": {"batch_id": run.batch_id}}

    def flush(self) -> None:
        self.flushes += 1


async def test_each_graph_run_gets_the_tracer_config_and_a_flush():
    tracer = RecordingTracer()
    graph = build_batch_graph(world().deps(), s.SETTINGS, checkpointer=s.memory_saver())
    await start_batch(graph, s.bundle(), "b1", APPS, tracer=tracer)

    assert tracer.runs == [
        TraceRun("start_batch", s.bundle().posting.id, "b1", tracer.runs[0].thread_id)
    ]
    assert tracer.runs[0].thread_id.endswith(":b1")
    assert tracer.flushes == 1
    nodes = {m.get("langgraph_node") for m in tracer.handler.metadata}
    assert {"intake", "applicant", "rank", "select"} <= nodes
    assert all(m.get("batch_id") == "b1" for m in tracer.handler.metadata)

    # A finished run is returned from the checkpoint: nothing runs, nothing traced.
    await resume_batch(graph, s.bundle(), "b1", tracer=tracer)
    assert (len(tracer.runs), tracer.flushes) == (1, 1)

    await retry_publishing(graph, s.bundle(), "b1", tracer=tracer)
    assert [r.use_case for r in tracer.runs] == ["start_batch", "retry_publishing"]
    assert tracer.flushes == 2


async def test_flush_happens_when_the_run_fails():
    class Boom(Exception):
        pass

    class FailingGraph:
        async def aget_state(self, config):
            return type("Snapshot", (), {"values": {}})()

        async def ainvoke(self, payload, config):
            raise Boom

    tracer = RecordingTracer()
    with pytest.raises(Boom):
        await start_batch(FailingGraph(), s.bundle(), "b2", APPS, tracer=tracer)
    assert tracer.flushes == 1


async def test_without_a_tracer_nothing_is_added():
    w = world()
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=s.memory_saver())
    out = await start_batch(graph, s.bundle(), "b3", APPS)
    assert len(out["results"]) == 2


@pytest.fixture
def exporter(monkeypatch):
    LangfuseResourceManager.reset()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-offline-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://langfuse.invalid")
    monkeypatch.setenv("LANGFUSE_MEDIA_UPLOAD_ENABLED", "false")
    monkeypatch.delenv("LANGFUSE_TRACING_ENABLED", raising=False)
    memory = InMemorySpanExporter()
    yield memory
    LangfuseResourceManager.reset()


async def test_batch_trace_carries_no_applicant_content(exporter):
    client = private_langfuse_client(
        tracing=True, tracer_provider=TracerProvider(), span_exporter=exporter
    )
    tracer = langfuse_run_tracer(client)
    w = world()
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=s.memory_saver())
    out = await start_batch(graph, s.bundle(), "b1", APPS, tracer=tracer)
    assert len(out["results"]) == 2

    spans = exporter.get_finished_spans()
    names = {span.name for span in spans}
    assert {"job-matching.start_batch", "applicant", "rank", "select"} <= names
    root = next(span for span in spans if span.name == "job-matching.start_batch")
    assert root.attributes["langfuse.trace.name"] == "job-matching.start_batch"
    sent = "\n".join(
        [span.name for span in spans]
        + [f"{k}={v}" for span in spans for k, v in span.attributes.items()]
        + [str(span.status.description) for span in spans]
    )
    for secret in (
        *(a.name for a in APPS),
        s.PHONE,
        "합성 지원서",
        "희망 기본급",
        "C1 4 a",
    ):
        assert secret not in sent
    assert not any(
        k.endswith((".input", ".output")) for span in spans for k in span.attributes
    )
