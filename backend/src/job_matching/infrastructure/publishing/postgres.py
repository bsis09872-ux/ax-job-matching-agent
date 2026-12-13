"""PostgreSQL publishing records (design v2 §6).

One row per (environment, card_key): the UNIQUE key Notion itself cannot give.
Every write is a compare-and-set on the row as it was read, so concurrent
publishers of one card cannot both proceed. Notion calls happen outside any
transaction; the publishing service recovers lost responses by card key.
Rows hold IDs, hashes and versions only — no applicant text.
"""

from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from job_matching.application.cards.models import PublishRecord

TABLE = "card_publish_records"
COLUMNS = (
    "card_key",
    "batch_id",
    "application_id",
    "status",
    "revision",
    "updated_at",
    "page_id",
    "page_url",
    "content_hash",
    "selection_version",
    "selected",
)
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    environment text NOT NULL CHECK (environment IN ('dev', 'prod', 'local')),
    card_key text NOT NULL,
    batch_id text NOT NULL,
    application_id text NOT NULL,
    status text NOT NULL
        CHECK (status IN ('creating', 'updating', 'published', 'failed')),
    revision integer NOT NULL CHECK (revision >= 1),
    updated_at timestamptz NOT NULL,
    page_id text,
    page_url text,
    content_hash text,
    selection_version text,
    selected boolean NOT NULL DEFAULT false,
    PRIMARY KEY (environment, card_key)
);
CREATE INDEX IF NOT EXISTS {TABLE}_batch ON {TABLE} (environment, batch_id);
"""


async def setup_publish_records(pool: AsyncConnectionPool[Any]) -> None:
    """Create the table if missing. Idempotent; never drops or alters columns."""
    async with pool.connection() as conn:
        await conn.execute(SCHEMA)


class PostgresPublishRecordStore:
    def __init__(self, pool: AsyncConnectionPool[Any], environment: str) -> None:
        if environment not in ("dev", "prod", "local"):
            raise ValueError("environment must be dev, prod or local")
        self._pool = pool
        self._env = environment

    async def get(self, card_key: str) -> PublishRecord | None:
        async with self._pool.connection() as conn:
            cur = conn.cursor(row_factory=dict_row)
            await cur.execute(
                f"SELECT {', '.join(COLUMNS)} FROM {TABLE} "
                "WHERE environment = %s AND card_key = %s",
                (self._env, card_key),
            )
            row = await cur.fetchone()
        return PublishRecord(**row) if row else None

    async def replace(self, expected: PublishRecord | None, new: PublishRecord) -> bool:
        values = [getattr(new, c) for c in COLUMNS]
        async with self._pool.connection() as conn:
            if expected is None:
                cur = await conn.execute(
                    f"INSERT INTO {TABLE} (environment, {', '.join(COLUMNS)}) "
                    f"VALUES (%s, {', '.join(['%s'] * len(COLUMNS))}) "
                    "ON CONFLICT DO NOTHING",
                    (self._env, *values),
                )
            else:
                sets = ", ".join(f"{c} = %s" for c in COLUMNS)
                cur = await conn.execute(
                    f"UPDATE {TABLE} SET {sets} WHERE environment = %s "
                    "AND card_key = %s AND status = %s AND revision = %s "
                    "AND updated_at = %s",
                    (
                        *values,
                        self._env,
                        expected.card_key,
                        expected.status,
                        expected.revision,
                        expected.updated_at,
                    ),
                )
            return cur.rowcount == 1

    async def list_batch(self, batch_id: str) -> list[PublishRecord]:
        async with self._pool.connection() as conn:
            cur = conn.cursor(row_factory=dict_row)
            await cur.execute(
                f"SELECT {', '.join(COLUMNS)} FROM {TABLE} "
                "WHERE environment = %s AND batch_id = %s ORDER BY card_key",
                (self._env, batch_id),
            )
            rows = await cur.fetchall()
        return [PublishRecord(**row) for row in rows]
