"""Checkpointer selection, settings, setup command and save/restore/resume.

The PostgreSQL tests run only when JOB_MATCHING_TEST_DATABASE_URL is set; each one
uses a throwaway schema and drops it. libpq opens its own sockets, so the offline
guard in conftest cannot stop them; the explicit variable is the opt-in.
"""

import asyncio
import operator
import os
import secrets
import sys
from collections import Counter
from contextlib import asynccontextmanager
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from job_matching import checkpoints, wiring
from job_matching.infrastructure.checkpoint import postgres
from job_matching.shared import aio
from job_matching.shared.config import CheckpointSettings
from job_matching.shared.errors import ConfigurationError

SECRET = "pw-" + "s" * 24
URL = f"postgresql://job_matching:{SECRET}@127.0.0.1:5435/job_matching"
ENV = (
    "JOB_MATCHING_CHECKPOINTER",
    "DATABASE_URL",
    "JOB_MATCHING_DB_POOL_MIN_SIZE",
    "JOB_MATCHING_DB_POOL_MAX_SIZE",
    "JOB_MATCHING_DB_POOL_TIMEOUT_SECONDS",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)


# ─── a three-step run whose middle step fails once ───


class RunState(TypedDict):
    steps: Annotated[list[str], operator.add]


THREAD = {"configurable": {"thread_id": "application-001"}}


def build_graph(saver, calls: Counter, fail_once: dict):
    def step(name):
        def node(_state):
            calls[name] += 1
            if fail_once.pop(name, False):
                raise RuntimeError("transient failure")
            return {"steps": [name]}

        return node

    graph = StateGraph(RunState)
    for name in ("a", "b", "c"):
        graph.add_node(name, step(name))
    graph.add_edge(START, "a")
    graph.add_edge("a", "b")
    graph.add_edge("b", "c")
    graph.add_edge("c", END)
    return graph.compile(checkpointer=saver)


async def fail_then_resume(saver) -> None:
    calls: Counter = Counter()
    app = build_graph(saver, calls, {"b": True})

    with pytest.raises(RuntimeError):
        await app.ainvoke({"steps": []}, THREAD)
    saved = await app.aget_state(THREAD)
    assert saved.values["steps"] == ["a"]
    assert saved.next == ("b",)

    done = await app.ainvoke(None, THREAD)  # resume from the saved checkpoint
    assert done["steps"] == ["a", "b", "c"]
    assert calls == Counter(a=1, b=2, c=1)  # a is not repeated

    other = await app.aget_state({"configurable": {"thread_id": "application-002"}})
    assert other.values == {}


async def restored_steps(saver) -> tuple[list[str] | None, tuple]:
    app = build_graph(saver, Counter(), {})
    state = await app.aget_state(THREAD)
    return state.values.get("steps"), state.next


# ─── settings ───


def test_backend_must_be_chosen_explicitly():
    with pytest.raises(ConfigurationError, match="JOB_MATCHING_CHECKPOINTER"):
        CheckpointSettings().require_backend()


def test_blank_values_are_unset_and_blank_pool_values_keep_defaults(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_CHECKPOINTER", " ")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("JOB_MATCHING_DB_POOL_MAX_SIZE", "")
    settings = CheckpointSettings()
    assert settings.checkpointer is None
    assert settings.database_url is None
    assert settings.pool_max_size == 5


def test_unknown_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_CHECKPOINTER", "sqlite")
    with pytest.raises(ValidationError):
        CheckpointSettings()


def test_pool_bounds_are_checked(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_DB_POOL_MIN_SIZE", "4")
    monkeypatch.setenv("JOB_MATCHING_DB_POOL_MAX_SIZE", "2")
    with pytest.raises(ValidationError, match="MAX_SIZE"):
        CheckpointSettings()


def test_database_url_is_required_validated_and_never_echoed(monkeypatch):
    with pytest.raises(ConfigurationError, match="DATABASE_URL is not set"):
        CheckpointSettings().require_database_url()

    monkeypatch.setenv("DATABASE_URL", f"mysql://u:{SECRET}@h/db")
    with pytest.raises(ConfigurationError) as error:
        CheckpointSettings().require_database_url()
    assert SECRET not in str(error.value)

    monkeypatch.setenv("DATABASE_URL", URL)
    settings = CheckpointSettings()
    assert settings.require_database_url() == URL
    assert SECRET not in repr(settings)


# ─── wiring: explicit choice, no fallback ───


def test_memory_backend_yields_an_in_memory_saver_that_resumes():
    async def scenario():
        async with wiring.build_checkpointer(
            CheckpointSettings(checkpointer="memory")
        ) as saver:
            assert isinstance(saver, InMemorySaver)
            await fail_then_resume(saver)
            assert await restored_steps(saver) == (["a", "b", "c"], ())
        # A new memory saver (a restarted process) has nothing: no persistence.
        assert await restored_steps(InMemorySaver()) == (None, ())

    aio.run(scenario())


def _forbid_connection(monkeypatch):
    def connect(*_args, **_kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(postgres, "postgres_checkpointer", connect)


def test_unset_backend_stops_before_anything_opens(monkeypatch):
    _forbid_connection(monkeypatch)

    async def scenario():
        async with wiring.build_checkpointer(CheckpointSettings()):
            pass

    with pytest.raises(ConfigurationError, match="JOB_MATCHING_CHECKPOINTER"):
        aio.run(scenario())


def test_postgres_without_url_is_an_error_not_a_memory_fallback(monkeypatch):
    _forbid_connection(monkeypatch)

    async def scenario():
        async with wiring.build_checkpointer(
            CheckpointSettings(checkpointer="postgres")
        ):
            pass

    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        aio.run(scenario())


def test_postgres_backend_opens_the_pool_with_the_configured_limits(monkeypatch):
    seen = {}
    sentinel = object()

    @asynccontextmanager
    async def fake(conninfo, **kwargs):
        seen.update(conninfo=conninfo, **kwargs)
        yield sentinel
        seen["closed"] = True

    monkeypatch.setattr(postgres, "postgres_checkpointer", fake)
    settings = CheckpointSettings(
        checkpointer="postgres",
        database_url=URL,
        pool_min_size=2,
        pool_max_size=3,
        pool_timeout=4,
    )

    async def scenario():
        async with wiring.build_checkpointer(settings) as saver:
            assert saver is sentinel

    aio.run(scenario())
    assert isinstance(seen.pop("serde"), JsonPlusSerializer)
    assert seen == {
        "conninfo": URL,
        "min_size": 2,
        "max_size": 3,
        "timeout": 4.0,
        "closed": True,
    }


# ─── Windows event loop ───


def test_loop_factory_picks_the_selector_loop_only_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert aio.loop_factory() is asyncio.SelectorEventLoop
    monkeypatch.setattr(sys, "platform", "linux")
    assert aio.loop_factory() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Proactor loop is Windows-only")
def test_proactor_loop_is_refused_with_a_clear_message():
    async def scenario():
        async with postgres.postgres_checkpointer(URL):
            pass

    with pytest.raises(postgres.CheckpointStoreError, match="Selector event loop"):
        asyncio.run(scenario(), loop_factory=asyncio.ProactorEventLoop)


# ─── setup / check command ───


def _fake_action(version):
    async def action(conninfo, *, timeout):
        assert conninfo == URL
        return postgres.SchemaStatus(version)

    return action


def test_command_needs_database_url(capsys):
    assert checkpoints.main(["check"], env_file=None) == 1
    assert "DATABASE_URL is not set" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("command", "attribute"),
    [("setup", "setup_schema"), ("check", "schema_status")],
)
def test_command_reports_a_current_schema(monkeypatch, capsys, command, attribute):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setattr(postgres, attribute, _fake_action(postgres.LATEST_VERSION))
    assert checkpoints.main([command], env_file=None) == 0
    out = capsys.readouterr()
    assert "(current)" in out.out
    assert SECRET not in out.out + out.err


def test_check_fails_when_tables_are_missing(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setattr(postgres, "schema_status", _fake_action(None))
    assert checkpoints.main(["check"], env_file=None) == 1
    assert "missing" in capsys.readouterr().out


def test_command_reports_store_errors_without_the_url(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", URL)

    async def unreachable(conninfo, *, timeout):
        raise postgres.CheckpointStoreError("Could not connect (OperationalError)")

    monkeypatch.setattr(postgres, "schema_status", unreachable)
    assert checkpoints.main(["check"], env_file=None) == 1
    err = capsys.readouterr().err
    assert "Could not connect" in err
    assert SECRET not in err


# ─── real PostgreSQL (opt-in) ───

TEST_URL = os.environ.get("JOB_MATCHING_TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(
    not TEST_URL, reason="set JOB_MATCHING_TEST_DATABASE_URL to run"
)


@pytest.fixture
def schema_conninfo():
    import psycopg
    from psycopg.conninfo import make_conninfo

    schema = "test_checkpoints_" + secrets.token_hex(4)
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield make_conninfo(TEST_URL, options=f"-c search_path={schema}")
    finally:
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


@needs_postgres
def test_postgres_refuses_to_open_before_setup(schema_conninfo):
    async def scenario():
        assert (await postgres.schema_status(schema_conninfo)).version is None
        async with postgres.postgres_checkpointer(schema_conninfo):
            pass

    with pytest.raises(postgres.CheckpointStoreError, match="checkpoints setup"):
        aio.run(scenario())


@needs_postgres
def test_postgres_saves_resumes_and_restores_after_restart(schema_conninfo):
    async def scenario():
        first = await postgres.setup_schema(schema_conninfo)
        again = await postgres.setup_schema(schema_conninfo)  # idempotent
        assert first.current and again.current

        async with postgres.postgres_checkpointer(schema_conninfo) as saver:
            await fail_then_resume(saver)
        # A new pool and saver, as after a process restart.
        async with postgres.postgres_checkpointer(schema_conninfo, max_size=1) as saver:
            return await restored_steps(saver)

    assert aio.run(scenario()) == (["a", "b", "c"], ())


@needs_postgres
def test_postgres_connection_errors_hide_the_password():
    from psycopg.conninfo import make_conninfo

    marker = "wrong-" + secrets.token_hex(8)
    bad = make_conninfo(TEST_URL, password=marker)

    async def status():
        await postgres.schema_status(bad, timeout=3)

    async def pool():
        async with postgres.postgres_checkpointer(bad, timeout=2):
            pass

    for scenario in (status, pool):
        with pytest.raises(postgres.CheckpointStoreError) as error:
            aio.run(scenario())
        assert marker not in str(error.value)
