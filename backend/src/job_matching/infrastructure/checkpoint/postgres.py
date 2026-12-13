"""LangGraph checkpoints in PostgreSQL through a psycopg async connection pool.

Tables are created by an explicit setup step (python -m job_matching.checkpoints
setup), never as a side effect of opening the checkpointer. Opening checks that
the tables exist and are current, so a missing migration stops start-up.

Error messages never include the connection string: it carries the password.
"""

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.base import SerializerProtocol
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from job_matching.shared.errors import JobMatchingError

# What AsyncPostgresSaver needs from every connection: autocommit (it manages its
# own transactions), dict rows, and no server-side prepared statements so the same
# settings also work behind a transaction-mode pooler.
CONNECTION_KWARGS: dict[str, Any] = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}
LATEST_VERSION = len(AsyncPostgresSaver.MIGRATIONS) - 1
SETUP_HINT = "run: python -m job_matching.checkpoints setup"


class CheckpointStoreError(JobMatchingError):
    """The checkpoint database cannot be used."""


@dataclass(frozen=True)
class SchemaStatus:
    version: int | None  # None: the tables do not exist
    latest: int = LATEST_VERSION

    @property
    def current(self) -> bool:
        return self.version == self.latest


def _require_selector_loop() -> None:
    if sys.platform == "win32" and isinstance(
        asyncio.get_running_loop(), asyncio.ProactorEventLoop
    ):
        raise CheckpointStoreError(
            "psycopg needs a Selector event loop on Windows; "
            "start the process with job_matching.shared.aio.run"
        )


async def _schema_version(conn: psycopg.AsyncConnection[Any]) -> int | None:
    found = await (
        await conn.execute("SELECT to_regclass('checkpoint_migrations') AS t")
    ).fetchone()
    if found is None or found["t"] is None:
        return None
    row = await (
        await conn.execute("SELECT max(v) AS v FROM checkpoint_migrations")
    ).fetchone()
    return None if row is None or row["v"] is None else int(row["v"])


@asynccontextmanager
async def _connection(
    conninfo: str, timeout: float
) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
    _require_selector_loop()
    try:
        conn = await psycopg.AsyncConnection.connect(
            conninfo, connect_timeout=max(1, round(timeout)), **CONNECTION_KWARGS
        )
    except psycopg.Error as e:
        raise CheckpointStoreError(
            f"Could not connect to the checkpoint database ({type(e).__name__})"
        ) from None
    async with conn:
        yield conn


async def schema_status(conninfo: str, *, timeout: float = 10.0) -> SchemaStatus:
    async with _connection(conninfo, timeout) as conn:
        return SchemaStatus(await _schema_version(conn))


async def setup_schema(conninfo: str, *, timeout: float = 10.0) -> SchemaStatus:
    """Create or migrate the checkpoint tables. Safe to run again."""
    async with _connection(conninfo, timeout) as conn:
        try:
            await AsyncPostgresSaver(conn).setup()
        except psycopg.Error as e:
            raise CheckpointStoreError(
                f"Checkpoint table setup failed ({type(e).__name__})"
            ) from None
        return SchemaStatus(await _schema_version(conn))


@asynccontextmanager
async def postgres_checkpointer(
    conninfo: str,
    *,
    min_size: int = 1,
    max_size: int = 5,
    timeout: float = 10.0,
    serde: SerializerProtocol | None = None,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a connection pool, check the tables, yield a saver, close the pool.

    ``serde`` limits which types a checkpoint may restore (wiring passes the
    graph's allow-list); None keeps LangGraph's default serializer.
    """
    _require_selector_loop()
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        kwargs=CONNECTION_KWARGS,
        name="job-matching-checkpoints",
        open=False,
    )
    try:
        await pool.open(wait=True, timeout=timeout)
    except PoolTimeout:
        await pool.close()
        raise CheckpointStoreError(
            f"Could not connect to the checkpoint database within {timeout:g}s"
        ) from None
    try:
        async with pool.connection() as conn:
            status = SchemaStatus(await _schema_version(conn))
        if not status.current:
            found = "missing" if status.version is None else f"at v{status.version}"
            raise CheckpointStoreError(
                f"Checkpoint tables are {found}, expected v{status.latest}; {SETUP_HINT}"
            )
        yield AsyncPostgresSaver(pool, serde=serde)
    finally:
        await pool.close()
