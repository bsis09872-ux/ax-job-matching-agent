"""Batch API over the real graph, use cases and memory checkpointer.

Collaborators are the demo stand-ins (no external call). Runs go through the
background task registry exactly as in the server; tests poll the status URL.
"""

import asyncio
import json
import logging
from pathlib import Path

import api_support as s
import pytest

from job_matching.application.use_cases.batch import BatchBusy
from job_matching.demo import demo_deps
from job_matching.demo.applications import demo_batch
from job_matching.presentation.api.app import LOOPBACK_HOSTS, create_app, local_origins
from job_matching.shared import aio

SAMPLE = Path(__file__).parents[2] / "fixtures" / "demo" / "batch-report.json"
APPS, FILES = demo_batch()
# A synthetic name and token that must never come back in a response or a log.
SECRET_NAME, SECRET_TOKEN = "홍길동비밀", "sk-test-SECRET-TOKEN-0000"


def body(batch_id: str | None = "b1", apps=APPS) -> dict:
    out = {
        "applications": [a.model_dump(exclude={"portfolio_submitted"}) for a in apps]
    }
    if batch_id:
        out["batch_id"] = batch_id
    return out


def world(**gate):
    documents = s.GatedDocuments(FILES, **gate)
    opener = s.Opener(demo_deps(FILES, documents=documents), s.memory_saver())
    return documents, opener


# ── health, docs ─────────────────────────────────────────


def test_health_and_docs():
    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        assert c.get("/health/live").json() == {"status": "ok"}
        assert c.get("/health/ready").json() == {
            "status": "ready",
            "checkpointer": "ok",
            "synthetic": True,
        }
        assert "swagger-ui" in c.get("/docs").text
        paths = c.get("/openapi.json").json()["paths"]
        assert set(paths) == {
            "/health/live",
            "/health/ready",
            "/api/batches",
            "/api/batches/{batch_id}",
            "/api/batches/{batch_id}/report",
            "/api/batches/{batch_id}/resume",
        }


def test_readiness_reports_a_broken_checkpointer_without_its_message():
    class Broken(type(s.memory_saver())):
        async def aget_tuple(self, config):
            raise RuntimeError(f"connection to {SECRET_TOKEN} failed")

    from job_matching import wiring

    opener = s.Opener(demo_deps(FILES), Broken(serde=wiring.build_checkpoint_serde()))
    with s.local_client(create_app(opener)) as c:
        r = c.get("/health/ready")
    assert r.status_code == 503
    assert r.json() == {
        "status": "not_ready",
        "checkpointer": "unavailable",
        "synthetic": True,
    }
    assert SECRET_TOKEN not in r.text


# ── start → status → report ──────────────────────────────


def test_start_returns_202_and_the_status_url_leads_to_the_report():
    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        r = c.post("/api/batches", json=body("demo-sample"))
        assert r.status_code == 202
        accepted = r.json()
        assert accepted == {
            "batch_id": "demo-sample",
            "state": "running",
            "status_url": "/api/batches/demo-sample",
        }
        assert r.headers["location"] == accepted["status_url"]

        status = s.wait(c, "demo-sample")
        assert status["state"] == "finished"
        assert status["run"]["use_case"] == "start_batch"
        assert status["run"]["state"] == "finished"
        assert status["checkpoint"] == {
            "exists": True,
            "pending": [],
            "same_policies": True,
        }
        # The API returns exactly what the demo CLI produces for the same batch.
        sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
        assert status["report"] == sample
        assert c.get("/api/batches/demo-sample/report").json() == sample


def test_generated_batch_id_when_omitted():
    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        r = c.post("/api/batches", json=body(None))
        assert r.status_code == 202
        batch_id = r.json()["batch_id"]
        assert batch_id.startswith("api-")
        assert s.wait(c, batch_id)["state"] == "finished"


def test_unknown_batch_is_404_everywhere():
    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        for r in (
            c.get("/api/batches/nope"),
            c.get("/api/batches/nope/report"),
            c.post("/api/batches/nope/resume"),
        ):
            assert r.status_code == 404
            assert r.json()["error"] == "batch_not_found"


# ── one run per batch ────────────────────────────────────


def test_concurrent_start_and_resume_on_a_running_batch_are_409():
    documents, opener = world(hold={APPS[0].resume_ref})
    with s.local_client(create_app(opener)) as c:
        assert c.post("/api/batches", json=body()).status_code == 202
        s.wait_for(documents.held.is_set)
        again = c.post("/api/batches", json=body())
        resume = c.post("/api/batches/b1/resume")
        assert (again.status_code, again.json()["error"]) == (409, "batch_busy")
        assert (resume.status_code, resume.json()["error"]) == (409, "batch_busy")
        assert c.get("/api/batches/b1").json()["state"] == "running"

        documents.released.set()
        assert s.wait(c, "b1")["state"] == "finished"
        exists = c.post("/api/batches", json=body())
        assert (exists.status_code, exists.json()["error"]) == (409, "batch_exists")
        done = c.post("/api/batches/b1/resume")  # finished: nothing re-runs
        assert done.status_code == 200 and done.json()["state"] == "finished"
    assert documents.calls[APPS[0].resume_ref] == 1


def test_resume_under_changed_policies_is_409():
    import dataclasses

    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        c.post("/api/batches", json=body())
        s.wait(c, "b1")
        service = opener.services[0]
        service.bundle = dataclasses.replace(
            service.bundle, versions={**service.bundle.versions, "x": "y"}
        )
        r = c.post("/api/batches/b1/resume")
    assert (r.status_code, r.json()["error"]) == (409, "policies_changed")


# ── validation ───────────────────────────────────────────


def test_validation_errors_name_fields_never_values():
    _, opener = world()
    bad = body()
    bad["applications"][0]["track"] = SECRET_NAME
    del bad["applications"][1]["name"]
    bad["applications"][2]["resume_ref"] = {"token": SECRET_TOKEN}
    bad["extra"] = SECRET_TOKEN
    with s.local_client(create_app(opener)) as c:
        r = c.post("/api/batches", json=bad)
        dup = c.post("/api/batches", json=body(apps=[APPS[0], APPS[0]]))
        path = c.get("/api/batches/not%20valid")
        broken = c.post(
            "/api/batches",
            content=f'{{"applications": "{SECRET_NAME}',
            headers={"content-type": "application/json"},
        )
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_request"
    assert {f["field"] for f in r.json()["fields"]} == {
        "body.applications.0.track",
        "body.applications.1.name",
        "body.applications.2.resume_ref",
        "body.extra",
    }
    assert dup.status_code == 422
    assert dup.json()["fields"] == [
        {"field": "body.applications", "type": "duplicate_application_id"}
    ]
    assert path.status_code == 422
    assert path.json()["fields"][0]["field"] == "path.batch_id"
    assert broken.status_code == 422
    for response in (r, dup, path, broken):
        assert SECRET_NAME not in response.text
        assert SECRET_TOKEN not in response.text


# ── failure, shutdown, restart ───────────────────────────


@pytest.mark.filterwarnings("ignore:coroutine 'arun_with_retry' was never awaited")
def test_a_failed_run_keeps_a_type_only_and_resumes(caplog):
    leak = f"{SECRET_NAME} {SECRET_TOKEN}"
    documents, opener = world(crash={APPS[0].resume_ref: s.Crash(leak)})

    class LeakySalary:
        async def salary_band(self, years, base_pay):
            raise RuntimeError(leak)

    opener.deps = demo_deps(FILES, documents=documents, salary=LeakySalary())
    caplog.set_level(logging.DEBUG)
    with s.local_client(create_app(opener)) as c:
        c.post("/api/batches", json=body())
        failed = s.wait(c, "b1")
        assert failed["state"] == "failed"
        assert failed["run"]["state"] == "failed"
        assert failed["run"]["error_type"] == "Crash"
        assert failed["checkpoint"]["pending"]
        texts = [c.get("/api/batches/b1").text, c.get("/api/batches/b1/report").text]

        documents.crash.clear()
        assert c.post("/api/batches/b1/resume").status_code == 202
        done = s.wait(c, "b1")
        assert done["state"] == "finished"
        assert done["run"]["use_case"] == "resume_batch"
        texts.append(json.dumps(done, ensure_ascii=False))
    for text in [*texts, caplog.text]:
        assert SECRET_NAME not in text and SECRET_TOKEN not in text
    assert "Crash" in caplog.text


def test_shutdown_cancels_running_runs_and_a_new_app_resumes_from_the_checkpoint():
    held = APPS[0].resume_ref
    documents, opener = world(hold={held})
    with s.local_client(create_app(opener)) as c:
        c.post("/api/batches", json=body())
        s.wait_for(documents.held.is_set)
        others = [a.resume_ref for a in APPS[1:]]
        s.wait_for(lambda: all(documents.calls[r] for r in others))
        assert c.get("/api/batches/b1").json()["state"] == "running"
        # The other applicants' writes are on the checkpoint before shutdown.
        s.wait_for_saved(opener.saver.get_tuple, "b1", len(APPS) - 1)
    # Leaving the client ran the lifespan shutdown: the run was cancelled.
    record = opener.services[0]._runs[f"batch:{s.BUNDLE.posting.id}:b1"]
    assert record.state == "cancelled" and record.task.done()
    assert record.finished_at is not None

    # A new app over the same checkpointer, as after a restart.
    documents.released.set()
    with s.local_client(create_app(opener)) as c:
        status = c.get("/api/batches/b1").json()
        assert status["state"] == "interrupted"
        assert status["run"] is None and status["checkpoint"]["pending"]
        assert c.post("/api/batches/b1/resume").status_code == 202
        assert s.wait(c, "b1")["state"] == "finished"
    assert documents.calls[held] == 2  # redone: it never finished
    assert all(documents.calls[r] == 1 for r in others)  # not redone


# ── localhost only ───────────────────────────────────────


def test_only_loopback_host_headers_are_accepted():
    _, opener = world()
    app = create_app(opener)
    with s.local_client(app) as c:
        assert c.get("/health/live").status_code == 200
        assert (
            c.get("/health/live", headers={"host": "localhost:8000"}).status_code == 200
        )
        assert (
            c.get("/health/live", headers={"host": "evil.example"}).status_code == 400
        )


def test_state_changing_requests_need_an_exact_own_origin():
    documents, opener = world()
    app = create_app(opener, allowed_origins=local_origins(LOOPBACK_HOSTS, 8000))
    refused = [
        "http://evil.example",
        "null",
        "http://127.0.0.1:8000.evil.example",  # a prefix is not a match
        "http://evil.example/http://127.0.0.1:8000",
        "http://127.0.0.1:9999",  # other port
        "https://127.0.0.1:8000",  # other scheme
        "http://127.0.0.1:8000/",
    ]
    with s.local_client(app) as c:
        for origin in refused:
            for r in (
                c.post("/api/batches", json=body(), headers={"origin": origin}),
                c.post("/api/batches/b1/resume", headers={"origin": origin}),
            ):
                assert r.status_code == 403, origin
                assert r.json()["error"] == "origin_not_allowed"
                assert origin not in r.text
        two = [("origin", "http://127.0.0.1:8000"), ("origin", "http://evil.example")]
        assert c.post("/api/batches/b1/resume", headers=two).status_code == 403
        # Nothing ran for any refused request.
        assert c.get("/api/batches/b1").status_code == 404
        assert not documents.calls

        # Reads are not checked: the browser keeps their answers from other sites.
        assert (
            c.get("/health/live", headers={"origin": "http://evil.example"}).status_code
            == 200
        )
        # The server's own pages (Swagger UI) and clients with no Origin work.
        own = {"origin": "http://LOCALHOST:8000"}
        assert c.post("/api/batches/b1/resume", headers=own).status_code == 404
        assert c.post("/api/batches/b1/resume").status_code == 404
        assert c.post("/api/batches", json=body(), headers=own).status_code == 202
        assert s.wait(c, "b1")["state"] == "finished"


def test_unexpected_errors_are_a_fixed_500_and_a_type_name_in_the_log(caplog):
    _, opener = world()
    caplog.set_level(logging.DEBUG)

    async def broken(batch_id):
        raise RuntimeError(f"{SECRET_NAME} {SECRET_TOKEN}")

    # The default TestClient re-raises whatever reaches the server; passing
    # proves the exception stops inside the app.
    with s.local_client(create_app(opener)) as c:
        opener.services[0].snapshot = broken
        responses = [
            c.get("/api/batches/b1"),
            c.get("/api/batches/b1/report"),
            c.post("/api/batches", json=body()),
        ]
    for r in responses:
        assert r.status_code == 500
        assert r.json() == {
            "error": "internal_error",
            "message": "Internal error",
            "fields": [],
        }
    assert SECRET_NAME not in caplog.text and SECRET_TOKEN not in caplog.text
    assert "RuntimeError" in caplog.text
    assert not any(r.exc_info for r in caplog.records)


def test_http_errors_use_the_error_body():
    _, opener = world()
    with s.local_client(create_app(opener)) as c:
        missing = c.get("/nope")
        method = c.delete("/api/batches/b1")
        host = c.get("/health/live", headers={"host": "evil.example"})
        unreadable = c.post(
            "/api/batches",
            content=b'{"applications": "\x80"}',  # not UTF-8: unreadable
            headers={"content-type": "application/json"},
        )
    assert (missing.status_code, missing.json()["error"]) == (404, "not_found")
    assert (method.status_code, method.json()["error"]) == (405, "method_not_allowed")
    assert "GET" in method.headers["allow"]
    assert (host.status_code, host.json()["error"]) == (400, "invalid_host")
    assert (unreadable.status_code, unreadable.json()["error"]) == (400, "bad_request")
    for r in (missing, method, host, unreadable):
        assert set(r.json()) == {"error", "message", "fields"}
        assert "detail" not in r.json()


class FailFirstInvoke:
    """The graph, except that the first run fails before writing anything."""

    def __init__(self, graph):
        self.graph, self.failed = graph, False

    def __getattr__(self, name):
        return getattr(self.graph, name)

    async def ainvoke(self, *args, **kwargs):
        if not self.failed:
            self.failed = True
            raise RuntimeError(SECRET_TOKEN)
        return await self.graph.ainvoke(*args, **kwargs)


def test_a_run_that_failed_before_its_first_checkpoint_is_started_again():
    documents, opener = world()
    with s.local_client(create_app(opener)) as c:
        service = opener.services[0]
        service.graph = FailFirstInvoke(service.graph)
        assert c.post("/api/batches", json=body()).status_code == 202
        failed = s.wait(c, "b1")
        assert failed["state"] == "failed"
        assert failed["run"]["error_type"] == "RuntimeError"
        assert failed["checkpoint"] == {
            "exists": False,
            "pending": [],
            "same_policies": None,
        }
        resume = c.post("/api/batches/b1/resume")
        assert (resume.status_code, resume.json()["error"]) == (
            409,
            "batch_not_started",
        )
        assert SECRET_TOKEN not in resume.text + json.dumps(failed)

        assert c.post("/api/batches", json=body()).status_code == 202
        assert s.wait(c, "b1")["state"] == "finished"
    assert all(n == 1 for n in documents.calls.values())


def test_one_active_batch_per_server():
    held = APPS[0].resume_ref
    documents, opener = world(hold={held})
    with s.local_client(create_app(opener)) as c:
        assert c.post("/api/batches", json=body("b1")).status_code == 202
        s.wait_for(documents.held.is_set)
        other = c.post("/api/batches", json=body("b2"))
        assert (other.status_code, other.json()["error"]) == (409, "server_busy")
        assert c.post("/api/batches/b2/resume").status_code == 404  # never started
        assert c.get("/api/batches/b2").status_code == 404

        documents.released.set()
        assert s.wait(c, "b1")["state"] == "finished"
        assert c.post("/api/batches", json=body("b2")).status_code == 202
        # A finished batch still answers while another one runs.
        assert c.post("/api/batches/b1/resume").status_code == 200
        assert s.wait(c, "b2")["state"] == "finished"


class SlowReads:
    """The graph with a pause in every state read, so two requests interleave."""

    def __init__(self, graph):
        self.graph = graph

    def __getattr__(self, name):
        return getattr(self.graph, name)

    async def aget_state(self, *args, **kwargs):
        await asyncio.sleep(0.01)
        return await self.graph.aget_state(*args, **kwargs)


def test_concurrent_starts_of_one_new_batch_claim_it_once():
    documents, opener = world()

    async def scenario():
        async with opener() as service:
            service.graph = SlowReads(service.graph)
            outcomes = await asyncio.gather(
                service.start("b1", APPS),
                service.start("b1", APPS),
                return_exceptions=True,
            )
            record = service._runs[s.thread_of("b1")]
            await record.task
            await service.aclose()
            return outcomes, record

    with asyncio.Runner(loop_factory=aio.loop_factory()) as runner:
        outcomes, record = runner.run(scenario())
    assert sorted(type(o).__name__ for o in outcomes) == ["BatchBusy", "NoneType"]
    assert any(isinstance(o, BatchBusy) for o in outcomes)
    assert record.state == "finished"
    assert all(n == 1 for n in documents.calls.values())  # evaluated once


class StaleReadFor:
    """The graph, but state reads by one chosen task wait for ``release``.

    The read itself happens at once, so what that task gets is the state from
    before whatever runs while it waits.
    """

    def __init__(self, graph):
        self.graph, self.task = graph, None
        self.waiting = asyncio.Event()
        self.release = asyncio.Event()

    def __getattr__(self, name):
        return getattr(self.graph, name)

    async def aget_state(self, *args, **kwargs):
        state = await self.graph.aget_state(*args, **kwargs)
        if asyncio.current_task() is self.task and not self.release.is_set():
            self.waiting.set()
            await self.release.wait()
        return state


def run_service(opener, scenario):
    async def main():
        async with opener() as service:
            try:
                return await scenario(service)
            finally:
                await service.aclose()

    with asyncio.Runner(loop_factory=aio.loop_factory()) as runner:
        return runner.run(main())


def test_a_start_whose_check_went_stale_is_refused_and_keeps_the_first_record():
    documents, opener = world()

    async def scenario(service):
        stale = service.graph = StaleReadFor(service.graph)
        second = asyncio.create_task(service.start("b1", APPS))
        stale.task = second
        await stale.waiting.wait()  # B saw no checkpoint and waits
        await service.start("b1", APPS)  # A starts and finishes meanwhile
        first = service._runs[s.thread_of("b1")]
        await first.task
        stale.release.set()
        outcome = await asyncio.gather(second, return_exceptions=True)
        return first, outcome[0], service._runs[s.thread_of("b1")]

    first, outcome, kept = run_service(opener, scenario)
    assert isinstance(outcome, BatchBusy)
    assert kept is first and first.state == "finished"
    assert all(n == 1 for n in documents.calls.values())


def test_status_read_while_the_run_ends_is_current():
    held = APPS[0].resume_ref
    documents, opener = world(hold={held})

    async def scenario(service):
        await service.start("b1", APPS)
        while not documents.held.is_set():
            await asyncio.sleep(0.005)
        stale = service.graph = StaleReadFor(service.graph)
        reading = asyncio.create_task(service.status("b1"))
        stale.task = reading
        await stale.waiting.wait()  # the status read saw a pending checkpoint
        documents.released.set()
        await service._runs[s.thread_of("b1")].task  # the run ends meanwhile
        stale.release.set()
        return await reading

    found = run_service(opener, scenario)
    assert found.run.state == "finished"
    assert found.snapshot.pending == ()  # read again: not "interrupted"
