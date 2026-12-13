"""Batch graph and its use cases: fan-out, ranking, selection, cards, resume."""

import dataclasses
import warnings

import graph_support as s
import pytest

from job_matching.application.cards.interim import InterimCardRenderer
from job_matching.application.graph.batch import build_batch_graph, results_version
from job_matching.application.graph.runtime import Retry
from job_matching.application.use_cases.batch import (
    BatchError,
    batch_thread_id,
    refresh_salary,
    resume_batch,
    retry_publishing,
    start_batch,
)

pytestmark = pytest.mark.asyncio

WEAK = ("C1 2 a", "C2 2 b", "C3 2 c", "C4 2 d", "C5 2 e", "연차 3", "희망 기본급 5000")
MID = ("C1 3 a", "C2 3 b", "C3 2 c", "C4 2 d", "C5 3 e", "연차 4", "희망 기본급 5500")


def batch_world() -> s.World:
    """A strong, D middle, B weak, C unreadable. Ratio 0.6 of 3 rankable → 2."""
    w = s.World()
    w.documents.files |= {
        "A-resume": s.document(*s.STRONG),
        "B-resume": s.document(*WEAK),
        "D-resume": s.document(*MID),
    }
    w.documents.fail["C-resume"] = -1
    return w


APPS = [s.application(i) for i in "ABCD"]


async def start(w: s.World, saver=None, apps=APPS, batch_id="b1", concurrency=2):
    saver = saver or s.memory_saver()
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=saver)
    out = await start_batch(
        graph, s.bundle(), batch_id, apps, max_concurrency=concurrency
    )
    return graph, saver, out


async def refresh(graph, w: s.World, retry: Retry):
    return await refresh_salary(
        graph,
        s.bundle(),
        "b1",
        salary=w.salary,
        publisher=w.publisher(),
        renderer=InterimCardRenderer(),
        retry=retry,
    )


async def test_batch_ranks_selects_and_publishes_the_selected():
    w = batch_world()
    _, _, out = await start(w)
    assert len(out["results"]) == 4
    assert [e.application_id for e in out["ranking"]] == ["A", "D", "B"]
    (selection,) = out["selections"]
    assert selection.selected == ["A", "D"]
    assert selection.results_version == out["results_version"]
    assert set(out["questions"]) == {"A", "D"}
    assert set(out["cards"]) == {"A", "D"}
    assert sorted(w.gateway.calls) == [("create", "A"), ("create", "D")]
    page = w.gateway.by_app("A")
    assert out["cards"]["A"] == page["url"]
    card = page["card"]
    assert card.batch_id == "b1" and card.questions
    assert page["selected"] is True and page["key"] == "b1:A"
    assert "## 07. 보상 참고" in page["markdown"] and "5000" not in page["markdown"]
    assert card.selection_version == f"fixture-0@{out['results_version']}"
    statuses = {r.application_id: r.salary_status for r in out["results"]}
    assert statuses == {
        "A": "success",
        "B": "success",
        "C": "not_applicable",
        "D": "success",
    }
    assert out["policy_versions"] == s.bundle().versions
    unreadable = next(r for r in out["results"] if r.application_id == "C")
    assert not unreadable.rankable and unreadable.issues[0].stage == "파싱"


async def test_empty_batch_finishes_without_cards():
    w = s.World()
    _, _, out = await start(w, apps=[])
    assert out["ranking"] == [] and out.get("cards", {}) == {}
    assert w.gateway.calls == []


async def test_duplicate_application_ids_are_refused():
    with pytest.raises(ValueError, match="unique"):
        await start(s.World(), apps=[s.application("A"), s.application("A")])


async def test_thread_ids_are_validated():
    assert batch_thread_id("p-1", "2026.12_a") == "batch:p-1:2026.12_a"
    with pytest.raises(BatchError):
        batch_thread_id("p", "x:y")


async def test_a_started_thread_cannot_be_started_again_and_resume_is_a_no_op():
    w = batch_world()
    graph, _, out = await start(w)
    with pytest.raises(BatchError, match="already exists"):
        await start_batch(graph, s.bundle(), "b1", APPS)
    calls = (w.tech.calls, len(w.gateway.calls))
    again = await resume_batch(graph, s.bundle(), "b1")
    assert again["cards"] == out["cards"]
    assert (w.tech.calls, len(w.gateway.calls)) == calls


async def test_resume_under_changed_policies_is_refused():
    w = batch_world()
    graph, _, _ = await start(w)
    changed = dataclasses.replace(
        s.bundle(), versions={**s.bundle().versions, "fde-selection-policy": "x"}
    )
    for step in (resume_batch, retry_publishing):
        with pytest.raises(BatchError, match="Policies changed"):
            await step(graph, changed, "b1")
    with pytest.raises(BatchError, match="does not exist"):
        await resume_batch(graph, s.bundle(), "other")


async def test_question_failure_is_recorded_and_the_card_still_goes_out():
    w = batch_world()
    w.questions.fail = {"D"}
    _, _, out = await start(w)
    assert [i.detail for i in out["system_issues"]] == [
        "D: 예상 질문 생성 실패 (TimeoutError)"
    ]
    assert set(out["cards"]) == {"A", "D"}
    assert w.gateway.by_app("D")["card"].questions == []


async def test_publishing_failure_is_retried_on_its_own_without_duplicates():
    w = batch_world()
    w.gateway.fail = {"D"}
    graph, _, out = await start(w)
    assert set(out["cards"]) == {"A"}
    assert [i.detail for i in out["system_issues"]] == [
        "D: 카드 발행 실패 (ConnectionError)"
    ]
    evaluations, ranking = w.tech.calls, out["ranking"]

    w.gateway.fail = set()
    out = await retry_publishing(graph, s.bundle(), "b1")
    assert set(out["cards"]) == {"A", "D"}
    assert [c for c in w.gateway.calls if c[1] == "A"] == [("create", "A")]  # unchanged
    assert len(w.gateway.pages) == 2
    assert w.tech.calls == evaluations and out["ranking"] == ranking


async def test_salary_refresh_updates_only_the_reference_and_cards():
    w = batch_world()
    w.salary.fail = -1
    graph, _, out = await start(w)
    assert {r.application_id: r.salary_status for r in out["results"]} == {
        "A": "failed",
        "B": "failed",
        "C": "not_applicable",
        "D": "failed",
    }
    assert all(r.rankable for r in out["results"] if r.application_id != "C")
    assert not out.get("system_issues")  # a salary failure is not a SystemIssue
    w.gateway.by_app("A")["hr_decision"] = "면접 진행"  # HR works on the card
    old_hash = w.gateway.by_app("A")["hash"]
    before = {k: out[k] for k in ("ranking", "selections", "results_version")}
    evaluations = (w.tech.calls, w.hr.calls, w.extractor.calls)

    w.salary.fail = 0
    retry = Retry(attempts=1)
    changed = await refresh(graph, w, retry)
    assert changed == {i: "success" for i in "ABD"}

    after = (
        await graph.aget_state(
            {"configurable": {"thread_id": "batch:fixture-posting:b1"}}
        )
    ).values
    assert {k: after[k] for k in before} == before  # no re-rank, no re-select
    assert (w.tech.calls, w.hr.calls, w.extractor.calls) == evaluations
    assert len(after["results"]) == 4 + 3  # append-only: a new entry per refresh
    latest = {r.application_id: r for r in after["results"]}
    assert all(latest[i].salary.level == "L3" for i in "ABD")
    assert all(latest[i].salary_status == "success" for i in "ABD")
    first = {r.application_id: r for r in reversed(after["results"])}
    assert first["A"].salary is None  # the original result entry is kept
    assert first["A"].salary_status == "failed"
    for i in "ABD":
        assert latest[i].model_dump(exclude={"salary", "salary_status"}) == first[
            i
        ].model_dump(exclude={"salary", "salary_status"})  # only salary changed
    assert latest["C"] == first["C"]  # not_applicable is not retried
    assert after["policy_versions"] == out["policy_versions"]
    assert not after.get("system_issues")
    assert (
        results_version([latest[i] for i in sorted(latest)])
        == before["results_version"]
    )  # salary fields are outside the version
    # Selected cards are updated in place; B has no card and gets none.
    updates = [c for c in w.gateway.calls if c[0] == "update"]
    assert sorted(updates) == [("update", "A"), ("update", "D")]
    page = w.gateway.by_app("A")
    assert page["card"].result.salary.level == "L3"
    assert page["hash"] != old_hash and page["hr_decision"] == "면접 진행"
    assert "보상 참고 조회 완료" in page["markdown"] and "7000" not in page["markdown"]
    assert len(w.gateway.pages) == 2
    assert after["card_revision"] == 2

    # Nothing left to refresh: a second call does nothing.
    assert await refresh(graph, w, retry) == {}


async def test_salary_refresh_that_fails_again_keeps_the_failure():
    w = batch_world()
    w.salary.fail = -1
    graph, _, _ = await start(w)
    changed = await refresh(graph, w, Retry(attempts=1))
    assert set(changed.values()) == {"failed"}
    state = (
        await graph.aget_state(
            {"configurable": {"thread_id": "batch:fixture-posting:b1"}}
        )
    ).values
    assert state["salary_retries"]["A"].attempts == 3  # 2 in the graph + 1 now
    assert len(state["results"]) == 4  # no new result entry on failure


# A queued sibling task is dropped when the crash aborts the step (LangGraph internals).
@pytest.mark.filterwarnings("ignore:coroutine 'arun_with_retry' was never awaited")
async def test_a_crashed_batch_resumes_without_redoing_finished_work():
    w = batch_world()
    w.documents.crash = {"B-resume"}
    saver = s.memory_saver()
    with pytest.raises(s.Crash):
        # One task at a time: A finishes before B crashes. Tasks still running
        # at the crash are redone on resume; finished ones keep their writes.
        await start(w, saver, concurrency=1)

    w.documents.crash = set()
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=saver)
    out = await resume_batch(graph, s.bundle(), "b1")
    assert [e.application_id for e in out["ranking"]] == ["A", "D", "B"]
    assert len(out["results"]) == 4
    assert set(out["cards"]) == {"A", "D"}
    assert w.documents.calls["A-resume"] == 1  # A finished before the crash
    assert w.documents.calls["B-resume"] == 2


async def test_checkpoints_hold_no_unmasked_text_and_restore_only_known_types():
    w = batch_world()
    graph, saver, out = await start(w)
    stored = s.stored_bytes(saver)
    assert "[연락처]".encode() in stored  # masked text is stored, so the scan sees it
    assert s.PHONE.encode() not in stored
    assert w.masker.seen_raw == 3

    with warnings.catch_warnings():
        warnings.simplefilter("error")  # an unregistered type would warn
        fresh = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=saver)
        restored = (
            await fresh.aget_state(
                {"configurable": {"thread_id": "batch:fixture-posting:b1"}}
            )
        ).values
    assert restored["results_version"] == out["results_version"]
    assert restored["salary_retries"]["A"].attempts == 1
    assert {r.salary_status for r in restored["results"]} == {
        "success",
        "not_applicable",
    }


async def test_results_version_changes_with_the_results():
    w = batch_world()
    _, _, out = await start(w)
    results = out["results"]
    assert results_version(results) != results_version(results[:-1])
