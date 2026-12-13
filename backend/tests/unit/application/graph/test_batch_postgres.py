"""Batch crash and resume on a real PostgreSQL checkpointer (opt-in).

Runs only with JOB_MATCHING_TEST_DATABASE_URL; each test uses a throwaway schema.
"""

import os
import secrets

import graph_support as s
import pytest

from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.use_cases.batch import resume_batch, start_batch
from job_matching.shared import aio
from job_matching.wiring import build_checkpoint_serde

TEST_URL = os.environ.get("JOB_MATCHING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="set JOB_MATCHING_TEST_DATABASE_URL to run"
)


@pytest.fixture
def schema_conninfo():
    import psycopg
    from psycopg.conninfo import make_conninfo

    schema = "test_batch_" + secrets.token_hex(4)
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield make_conninfo(TEST_URL, options=f"-c search_path={schema}")
    finally:
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


@pytest.mark.filterwarnings("ignore:coroutine 'arun_with_retry' was never awaited")
def test_batch_resumes_from_postgres_after_a_crash_and_restart(schema_conninfo):
    from job_matching.infrastructure.checkpoint import postgres

    w = s.World()
    w.documents.files |= {
        "A-resume": s.document(*s.STRONG),
        "B-resume": s.document(*s.STRONG[:-1], "희망 기본급 7000"),
    }
    w.documents.crash = {"B-resume"}
    apps = [s.application("A"), s.application("B")]

    async def crash():
        await postgres.setup_schema(schema_conninfo)
        async with postgres.postgres_checkpointer(
            schema_conninfo, serde=build_checkpoint_serde()
        ) as saver:
            graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=saver)
            await start_batch(graph, s.bundle(), "pg1", apps, max_concurrency=1)

    async def resume():
        # A new pool and saver, as after a process restart.
        async with postgres.postgres_checkpointer(
            schema_conninfo, serde=build_checkpoint_serde()
        ) as saver:
            graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=saver)
            return await resume_batch(graph, s.bundle(), "pg1")

    with pytest.raises(s.Crash):
        aio.run(crash())
    w.documents.crash = set()
    out = aio.run(resume())
    assert set(out["cards"]) == {"A", "B"}
    assert w.documents.calls["A-resume"] == 1
    assert w.masker.seen_raw == 2
