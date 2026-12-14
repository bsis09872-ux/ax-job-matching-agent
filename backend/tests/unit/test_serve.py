"""The API composition root: settings checks, production wiring, event loop.

The production path is assembled by wiring exactly as `evaluate run`, with the
same doubles at the external edges as test_evaluate (Drive, KorDoc engine,
model, Langfuse prompts, salary MCP).
"""

import asyncio
import importlib.util
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from job_matching import serve, wiring

_spec = importlib.util.spec_from_file_location(
    "evaluate_edges", Path(__file__).with_name("test_evaluate.py")
)
edges_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(edges_module)
edges = edges_module.edges  # the same fixture: doubles at the external edges

RUN = ["--io-retries", "1", "--llm-retries", "1", "--output-fix-attempts", "1"]


class NoServe:
    def __init__(self):
        self.calls = []

    def __call__(self, app, *, host, port):
        self.calls.append((app, host, port))
        return True


def test_non_loopback_bind_needs_an_allowlist(edges, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOB_MATCHING_API_HOST", "0.0.0.0")
    fake = NoServe()
    argv = ["--cards-dir", str(tmp_path), *RUN]
    assert serve.main(argv, env_file=None, serve=fake) == 1
    assert "JOB_MATCHING_API_ALLOWED_HOSTS" in capsys.readouterr().err
    assert not fake.calls

    monkeypatch.setenv("JOB_MATCHING_API_ALLOWED_HOSTS", "eval.internal")
    assert serve.main(argv, env_file=None, serve=fake) == 0
    app, host, _port = fake.calls[0]
    assert host == "0.0.0.0"
    with TestClient(app, base_url="http://127.0.0.1") as c:  # not in the allowlist
        assert c.get("/health/live").status_code == 400
    with TestClient(app, base_url="http://eval.internal") as c:
        assert c.get("/health/live").status_code == 200


def test_serve_with_deep_agent_enabled_stops_like_evaluate(
    edges, tmp_path, monkeypatch
):
    monkeypatch.setenv("JOB_MATCHING_DEEP_AGENT_ENABLED", "true")
    fake = NoServe()
    assert (
        serve.main(
            ["--cards-dir", str(tmp_path / "c"), *RUN], env_file=None, serve=fake
        )
        == 0
    )
    app = fake.calls[0][0]
    # The lifespan opens production deps; enabling exploration has no agreed
    # settings source, so start-up fails before Drive or KorDoc opens.
    with pytest.raises(
        Exception, match="Deep Agent|exploration|JOB_MATCHING_PROMPT_EXPLORER"
    ):
        with TestClient(app, base_url="http://127.0.0.1"):
            pass
    _, _, opened = edges
    assert opened == []


def test_loopback_is_the_default_bind():
    settings = serve.ApiServerSettings()
    assert (settings.host, settings.port) == ("127.0.0.1", 8000)
    assert serve.host_allowlist(settings) == ["127.0.0.1", "localhost", "[::1]"]


def test_ipv6_loopback_bind_accepts_its_own_host_and_origin(
    edges, tmp_path, monkeypatch
):
    monkeypatch.setenv("JOB_MATCHING_API_HOST", "::1")
    monkeypatch.setenv("JOB_MATCHING_API_PORT", "8123")
    fake = NoServe()
    assert (
        serve.main(["--cards-dir", str(tmp_path), *RUN], env_file=None, serve=fake) == 0
    )
    app, host, port = fake.calls[0]
    assert (host, port) == ("::1", 8123)
    with TestClient(app, base_url="http://[::1]:8123") as c:
        assert c.get("/health/live").status_code == 200
        own = {"origin": "http://[::1]:8123"}
        foreign = {"origin": "http://evil.example"}
        # Same-origin POST passes the Origin check (then fails validation).
        assert c.post("/api/batches", json={}, headers=own).status_code == 422
        assert c.post("/api/batches", json={}, headers=foreign).status_code == 403


def test_a_loopback_bind_accepts_its_own_address(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_API_HOST", "127.0.0.2")
    assert "127.0.0.2" in serve.host_allowlist(serve.ApiServerSettings())


def test_allowed_hosts_are_exact_names(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_API_HOST", "0.0.0.0")
    monkeypatch.setenv("JOB_MATCHING_API_ALLOWED_HOSTS", "::1, Eval.Internal")
    settings = serve.ApiServerSettings()
    assert serve.host_allowlist(settings) == ["[::1]", "eval.internal"]
    monkeypatch.setenv("JOB_MATCHING_API_ALLOWED_HOSTS", "*.internal")
    with pytest.raises(serve.ConfigurationError, match="wildcard"):
        serve.host_allowlist(serve.ApiServerSettings())


def test_missing_settings_stop_before_anything_listens(
    edges, tmp_path, monkeypatch, capsys
):
    fake = NoServe()
    assert serve.main(["--cards-dir", str(tmp_path)], env_file=None, serve=fake) == 1
    assert "--io-retries" in capsys.readouterr().err
    monkeypatch.delenv("JOB_MATCHING_POLICY_DIR")
    assert (
        serve.main(["--cards-dir", str(tmp_path), *RUN], env_file=None, serve=fake) == 1
    )
    assert "JOB_MATCHING_POLICY_DIR" in capsys.readouterr().err
    assert not fake.calls


def test_production_wiring_serves_a_real_path_batch(edges, tmp_path, monkeypatch):
    model, parser, opened = edges
    opens = []
    original = wiring.open_evaluation_deps

    def tracked(**kwargs):
        opens.append(sorted(kwargs))
        return original(**kwargs)

    monkeypatch.setattr(wiring, "open_evaluation_deps", tracked)
    fake = NoServe()
    cards = tmp_path / "cards"
    assert serve.main(["--cards-dir", str(cards), *RUN], env_file=None, serve=fake) == 0
    app = fake.calls[0][0]
    assert not opens  # nothing opened before the server runs the lifespan

    applications = [
        {
            "id": "A",
            "name": edges_module.NAME,
            "track": "경력",
            "resume_ref": "drive-a",
        },
        {
            "id": "B",
            "name": edges_module.OTHER,
            "track": "경력",
            "resume_ref": "drive-b",
        },
    ]
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/health/ready").json()["synthetic"] is False
        r = c.post(
            "/api/batches", json={"batch_id": "t1", "applications": applications}
        )
        assert r.status_code == 202
        status = edges_module_wait(c, "t1")
    assert status["state"] == "finished"
    assert status["report"]["synthetic"] is False
    # Same assembly as evaluate, including the Deep Agent switch (off here).
    assert opens == [
        [
            "api_fallback",
            "deep_agent_enabled",
            "kordoc",
            "llm",
            "names",
            "prompts",
            "publisher",
            "salary",
        ]
    ]
    assert parser.closed  # the lifespan closed the collaborators
    assert (cards / "cards.json").is_file()
    sent = "\n".join(model.seen)
    assert edges_module.NAME not in sent and edges_module.PHONE not in sent


def edges_module_wait(client, batch_id):
    import time

    for _ in range(3000):
        body = client.get(f"/api/batches/{batch_id}").json()
        if body["state"] != "running":
            return body
        time.sleep(0.01)
    raise AssertionError("batch did not finish")


def test_uvicorn_runs_on_the_shared_aio_loop(monkeypatch):
    """psycopg's async mode needs a selector loop on Windows, as the CLI uses."""
    import uvicorn

    seen = {}

    class FakeServer:
        def __init__(self, config):
            seen["config"] = config
            self.started = True

        async def serve(self):
            seen["loop"] = type(asyncio.get_running_loop())

    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    assert serve.run_server(object(), host="127.0.0.1", port=8123) is True
    config = seen["config"]
    assert (config.host, config.port, config.access_log) == ("127.0.0.1", 8123, False)
    if sys.platform == "win32":
        assert issubclass(seen["loop"], asyncio.SelectorEventLoop)


KORDOC_NODE = os.environ.get("JOB_MATCHING_TEST_KORDOC_NODE")
KORDOC_CLI = os.environ.get("JOB_MATCHING_TEST_KORDOC_CLI")


@pytest.mark.skipif(
    not (KORDOC_NODE and KORDOC_CLI),
    reason="set JOB_MATCHING_TEST_KORDOC_NODE and _CLI to run",
)
def test_kordoc_engine_runs_on_the_server_loop(monkeypatch):
    """The KorDoc worker starts on the loop uvicorn is given (no network)."""
    import uvicorn

    engine_tests = importlib.util.spec_from_file_location(
        "kordoc_engine_tests",
        Path(__file__).parent / "infrastructure/parsers/test_kordoc_engine.py",
    )
    module = importlib.util.module_from_spec(engine_tests)
    engine_tests.loader.exec_module(module)
    result = {}

    class ParsingServer:
        def __init__(self, config):
            self.started = True

        async def serve(self):
            async with module.make("markdown") as parser:
                result["text"] = await parser.parse(
                    module.synthetic_pdf([module.LINES]), kind="이력서"
                )

    monkeypatch.setattr(uvicorn, "Server", ParsingServer)
    assert serve.run_server(object(), host="127.0.0.1", port=8124)
    assert "Synthetic resume" in result["text"]
