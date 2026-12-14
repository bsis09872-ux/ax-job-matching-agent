"""Shared helpers for the batch API tests: demo collaborators, gates, polling."""

import asyncio
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from job_matching import wiring
from job_matching.demo import DEMO_SETTINGS
from job_matching.demo.__main__ import FIXTURE_POLICIES
from job_matching.presentation.api.service import BatchService
from job_matching.shared import aio

BUNDLE = wiring.build_policy_bundle(FIXTURE_POLICIES)
DONE = ("finished", "failed", "interrupted")


class Crash(BaseException):
    """Escapes every retry and error handler, like a process dying mid-run."""


class GatedDocuments:
    """DocumentSource that holds chosen refs until ``release`` (thread-safe)."""

    def __init__(self, files: dict[str, bytes], hold=(), crash=()) -> None:
        self.files = files
        self.hold = set(hold)
        self.crash: dict[str, BaseException] = dict(crash)
        self.released = threading.Event()
        self.held = threading.Event()
        self.calls: Counter[str] = Counter()

    async def fetch(self, ref: str) -> bytes:
        self.calls[ref] += 1
        if ref in self.crash:
            raise self.crash[ref]
        if ref in self.hold:
            self.held.set()
            while not self.released.is_set():
                await asyncio.sleep(0.005)
        return self.files[ref]


class Opener:
    """Service opener that keeps the services it opened, for assertions."""

    def __init__(self, deps, saver, *, synthetic=True, settings=DEMO_SETTINGS):
        self.deps, self.saver = deps, saver
        self.synthetic, self.settings = synthetic, settings
        self.services: list[BatchService] = []

    @asynccontextmanager
    async def __call__(self):
        graph = wiring.build_graph(self.deps, self.settings, self.saver)
        service = BatchService(graph, BUNDLE, synthetic=self.synthetic)
        self.services.append(service)
        yield service


def memory_saver():
    from langgraph.checkpoint.memory import InMemorySaver

    return InMemorySaver(serde=wiring.build_checkpoint_serde())


def local_client(app) -> TestClient:
    # Same loop as the served app (shared.aio): a selector loop on Windows, which
    # psycopg needs; TestClient would otherwise pick the default Proactor loop.
    return TestClient(
        app,
        base_url="http://127.0.0.1",
        backend_options={"loop_factory": aio.loop_factory()},
    )


def wait(client: TestClient, batch_id: str, until=DONE, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        body = client.get(f"/api/batches/{batch_id}").json()
        if body.get("state") in until:
            return body
        assert time.monotonic() < deadline, body
        time.sleep(0.01)


def wait_for(predicate, timeout=10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def thread_of(batch_id: str) -> str:
    return f"batch:{BUNDLE.posting.id}:{batch_id}"


def saved_tasks(get_tuple, batch_id: str) -> int:
    """Finished tasks whose writes the latest batch checkpoint holds.

    While applicants run in parallel, each one that finishes leaves its writes
    on the checkpoint before the step ends; this counts them.
    """
    found = get_tuple({"configurable": {"thread_id": thread_of(batch_id)}})
    return len({w[0] for w in found.pending_writes}) if found else 0


def wait_for_saved(get_tuple, batch_id: str, count: int, timeout=10.0) -> None:
    wait_for(lambda: saved_tasks(get_tuple, batch_id) >= count, timeout)
