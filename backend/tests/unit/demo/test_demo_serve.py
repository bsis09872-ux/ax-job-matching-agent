"""The synthetic API server: same app, demo collaborators, no external call."""

import json

from fastapi.testclient import TestClient

from job_matching.demo import serve as demo_serve


def test_print_request_is_a_valid_start_body(capsys):
    assert demo_serve.main(["--print-request"], env_file=None) == 0
    body = json.loads(capsys.readouterr().out)
    assert len(body["applications"]) == 12


def test_demo_server_runs_a_synthetic_batch(capsys):
    served = []

    def run(app, *, host, port):
        served.append((app, host, port))
        return True

    assert demo_serve.main([], env_file=None, run=run) == 0
    app, host, port = served[0]
    assert (host, port) == ("127.0.0.1", 8000)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        r = c.post("/api/batches", json={"batch_id": "d1", **demo_serve.request_body()})
        assert r.status_code == 202
        for _ in range(3000):
            status = c.get("/api/batches/d1").json()
            if status["state"] != "running":
                break
        assert status["state"] == "finished"
        assert status["report"]["synthetic"] is True


def test_demo_server_refuses_postgres_without_a_database_url(capsys):
    assert demo_serve.main(["--checkpointer", "postgres"], env_file=None, run=None) == 1
    assert "DATABASE_URL" in capsys.readouterr().err
