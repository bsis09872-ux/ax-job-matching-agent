"""Batch API restart and resume on a real PostgreSQL checkpointer (opt-in).

Runs only with JOB_MATCHING_TEST_DATABASE_URL. Each test works in a throwaway
schema it creates and drops, so existing tables and threads are never touched.
Collaborators are the demo stand-ins: no model or other external call.
"""

import os
import secrets
from contextlib import asynccontextmanager, contextmanager

import api_support as s
import pytest

from job_matching import wiring
from job_matching.demo import DEMO_SETTINGS, demo_deps
from job_matching.demo.applications import demo_batch
from job_matching.presentation.api.app import create_app
from job_matching.presentation.api.service import BatchService

TEST_URL = os.environ.get("JOB_MATCHING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="set JOB_MATCHING_TEST_DATABASE_URL to run"
)
APPS, FILES = demo_batch()


@pytest.fixture
def schema_conninfo():
    import psycopg
    from psycopg.conninfo import make_conninfo

    schema = "test_api_" + secrets.token_hex(4)
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield make_conninfo(TEST_URL, options=f"-c search_path={schema}")
    finally:
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


def postgres_opener(conninfo: str, deps):
    """A new pool and saver per app, as a restarted process would open."""

    @asynccontextmanager
    async def open_service():
        from job_matching.infrastructure.checkpoint import postgres

        await postgres.setup_schema(conninfo)
        async with postgres.postgres_checkpointer(
            conninfo, serde=wiring.build_checkpoint_serde()
        ) as saver:
            graph = wiring.build_graph(deps, DEMO_SETTINGS, saver)
            yield BatchService(graph, s.BUNDLE, synthetic=True)

    return open_service


@contextmanager
def checkpoint_reader(conninfo: str):
    """A synchronous reader of the same tables, for the test thread to poll."""
    from langgraph.checkpoint.postgres import PostgresSaver

    with PostgresSaver.from_conn_string(conninfo) as saver:
        saver.serde = wiring.build_checkpoint_serde()
        yield saver.get_tuple


def test_status_and_resume_survive_a_restart(schema_conninfo):
    batch_id = "api-pg-" + secrets.token_hex(4)
    held = APPS[0].resume_ref
    documents = s.GatedDocuments(FILES, hold={held})
    opener = postgres_opener(schema_conninfo, demo_deps(FILES, documents=documents))
    body = {
        "batch_id": batch_id,
        "applications": [a.model_dump(exclude={"portfolio_submitted"}) for a in APPS],
    }

    with s.local_client(create_app(opener)) as c:
        assert c.get("/health/ready").json()["checkpointer"] == "ok"
        assert c.post("/api/batches", json=body).status_code == 202
        s.wait_for(documents.held.is_set)
        others = [a.resume_ref for a in APPS[1:]]
        s.wait_for(lambda: all(documents.calls[r] for r in others))
        assert c.get(f"/api/batches/{batch_id}").json()["state"] == "running"
        # The others' writes are in PostgreSQL before shutdown.
        with checkpoint_reader(schema_conninfo) as get_tuple:
            s.wait_for_saved(get_tuple, batch_id, len(APPS) - 1)
    # Shutdown cancelled the run and closed the pool.

    documents.released.set()
    with s.local_client(create_app(opener)) as c:
        status = c.get(f"/api/batches/{batch_id}").json()
        assert status["state"] == "interrupted"
        assert status["run"] is None and status["checkpoint"]["pending"]
        assert c.post(f"/api/batches/{batch_id}/resume").status_code == 202
        done = s.wait(c, batch_id)
        assert done["state"] == "finished"
        assert done["report"]["counts"]["applications"] == len(APPS)
    assert documents.calls[held] == 2
    assert all(documents.calls[r] == 1 for r in others)

    # A third process only reads: the finished report comes from PostgreSQL.
    with s.local_client(create_app(opener)) as c:
        again = c.get(f"/api/batches/{batch_id}").json()
        assert again["state"] == "finished" and again["run"] is None
        assert again["report"] == done["report"]
