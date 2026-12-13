"""Publishing records: compare-and-set, batch listing, environment isolation."""

import os
import secrets
from datetime import UTC, datetime

import pytest

from job_matching.application.cards.models import PublishRecord
from job_matching.infrastructure.publishing.memory import InMemoryPublishRecordStore
from job_matching.shared import aio

TEST_URL = os.environ.get("JOB_MATCHING_TEST_DATABASE_URL")
T0 = datetime(2026, 12, 13, 9, 0, 0, 123456, tzinfo=UTC)


def record(key="b1:A", **update) -> PublishRecord:
    base = PublishRecord(
        card_key=key,
        batch_id="b1",
        application_id=key.split(":")[1],
        status="creating",
        revision=1,
        updated_at=T0,
    )
    return base.model_copy(update=update)


async def exercise(store_for):
    dev, prod = store_for("dev"), store_for("prod")
    first = record()
    assert await dev.replace(None, first)
    assert not await dev.replace(None, first)  # the key is unique
    assert await prod.replace(None, first)  # another environment, another row

    done = first.model_copy(
        update={"status": "published", "page_id": "p1", "page_url": "u"}
    )
    assert not await dev.replace(record(revision=9), done)  # stale expectation
    assert await dev.replace(first, done)
    assert not await dev.replace(first, done)
    assert await dev.get("b1:A") == done
    assert (await prod.get("b1:A")).status == "creating"

    await dev.replace(None, record("b1:B"))
    await dev.replace(None, record("b2:C", batch_id="b2"))
    assert [r.card_key for r in await dev.list_batch("b1")] == ["b1:A", "b1:B"]
    assert await dev.get("missing") is None


@pytest.mark.asyncio
async def test_memory_store():
    stores = {}
    await exercise(lambda env: stores.setdefault(env, InMemoryPublishRecordStore(env)))


@pytest.mark.skipif(not TEST_URL, reason="set JOB_MATCHING_TEST_DATABASE_URL to run")
def test_postgres_store():
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg_pool import AsyncConnectionPool

    from job_matching.infrastructure.publishing.postgres import (
        PostgresPublishRecordStore,
        setup_publish_records,
    )

    schema = "test_records_" + secrets.token_hex(4)
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    conninfo = make_conninfo(TEST_URL, options=f"-c search_path={schema}")

    async def scenario():
        async with AsyncConnectionPool(conninfo, open=False) as pool:
            await setup_publish_records(pool)
            await setup_publish_records(pool)  # idempotent
            await exercise(lambda env: PostgresPublishRecordStore(pool, env))
            with pytest.raises(ValueError):
                PostgresPublishRecordStore(pool, "staging")

    try:
        aio.run(scenario())
    finally:
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')
