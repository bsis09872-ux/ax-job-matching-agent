"""Server shutdown while the real KorDoc engine is parsing (opt-in).

Runs only with JOB_MATCHING_TEST_KORDOC_NODE and _CLI (no network: the worker
runs offline on a synthetic PDF). On Windows the server's selector loop uses
the threaded KorDoc client, whose in-flight parse a task cancellation cannot
stop: shutdown must still end cleanly, wait for that parse instead of racing
it, and leave no temporary directory behind.
"""

import importlib.util
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import api_support as s
import pytest

from job_matching import wiring
from job_matching.demo import DEMO_SETTINGS, demo_deps
from job_matching.demo.applications import demo_batch
from job_matching.presentation.api.app import create_app
from job_matching.presentation.api.service import BatchService

pytestmark = pytest.mark.skipif(
    not (
        os.environ.get("JOB_MATCHING_TEST_KORDOC_NODE")
        and os.environ.get("JOB_MATCHING_TEST_KORDOC_CLI")
    ),
    reason="set JOB_MATCHING_TEST_KORDOC_NODE and _CLI to run",
)

_spec = importlib.util.spec_from_file_location(
    "kordoc_engine_tests",
    Path(__file__).parents[1] / "infrastructure/parsers/test_kordoc_engine.py",
)
engine = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(engine)

APPS, FILES = demo_batch()
# Long enough that a parse is still running when the server stops.
PDF = engine.synthetic_pdf([[f"line {i} {j}" for j in range(40)] for i in range(1500)])


class PdfDocuments:
    def __init__(self) -> None:
        self.calls = 0

    async def fetch(self, ref: str) -> bytes:
        self.calls += 1
        return PDF


def test_shutdown_during_a_real_kordoc_parse_ends_cleanly():
    parsers, services = [], []

    @asynccontextmanager
    async def open_service():
        async with engine.make("markdown") as parser:
            parsers.append(parser)
            deps = demo_deps(FILES, documents=PdfDocuments(), parser=parser)
            graph = wiring.build_graph(deps, DEMO_SETTINGS, s.memory_saver())
            service = BatchService(graph, s.BUNDLE, synthetic=True)
            services.append(service)
            yield service

    body = {
        "batch_id": "k1",
        "applications": [a.model_dump(exclude={"portfolio_submitted"}) for a in APPS],
    }
    with s.local_client(create_app(open_service)) as c:
        assert c.post("/api/batches", json=body).status_code == 202
        root = Path(parsers[0]._root)
        # A parse is in flight once its work directory exists under the root.
        s.wait_for(lambda: any(root.iterdir()), timeout=30)
        assert c.get("/api/batches/k1").json()["state"] == "running"
        stopping = time.monotonic()
    # Leaving the client ran the shutdown: runs cancelled, then KorDoc closed.
    took = time.monotonic() - stopping

    record = services[0]._runs[s.thread_of("k1")]
    assert record.state == "cancelled" and record.task.done()
    assert not root.exists()  # the engine's temporary directory is gone
    assert parsers[0]._client is None and parsers[0]._closed
    assert took < 60  # bounded by the in-flight parse, not hung
    assert engine.leftovers() == []
