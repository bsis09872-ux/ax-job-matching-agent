"""Card publishing rules (card design v3 §6) on a fake card database."""

import graph_support as s
import pytest

from job_matching.application.card import render_card
from job_matching.application.cards.models import SelectionSyncRequest
from job_matching.application.cards.publishing import content_hash, prepare_request
from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.use_cases.batch import start_batch
from job_matching.domain.state import EvaluationResult

pytestmark = pytest.mark.asyncio


async def finished_batch(apps="AB"):
    """Run a small batch once and return (world, final state)."""
    w = s.World()
    for i in apps:
        w.documents.files[f"{i}-resume"] = s.document(*s.STRONG)
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=s.memory_saver())
    out = await start_batch(graph, s.bundle(), "b1", [s.application(i) for i in apps])
    return w, out


def request_for(w, app_id, **card_update):
    card = w.gateway.by_app(app_id)["card"].model_copy(update=card_update)
    return prepare_request(card)


def with_salary_status(card, status):
    data = card.result.model_dump()
    if status != "success":
        data |= {"salary": None, "salary_status": status}
    return card.model_copy(update={"result": EvaluationResult.model_validate(data)})


async def test_the_body_is_the_common_renderer_and_the_hash_is_its_hash():
    w, out = await finished_batch(apps="A")
    page = w.gateway.by_app("A")
    assert page["markdown"] == render_card(page["card"])
    assert page["hash"] == content_hash(page["markdown"])
    # selection_version is the selection policy's version (v3 §2, §8).
    assert page["card"].selection_version == s.bundle().selection.version


async def test_same_body_is_unchanged_and_makes_no_write():
    w, out = await finished_batch()
    calls = len(w.gateway.calls)
    result = await w.publisher().publish(request_for(w, "A"))
    assert result.action == "unchanged"
    assert len(w.gateway.calls) == calls


async def test_a_changed_body_updates_the_same_page_and_keeps_hr_values():
    w, out = await finished_batch()
    page = w.gateway.by_app("A")
    page["hr_decision"] = "보류"
    questions = [*page["card"].questions, *page["card"].questions]
    result = await w.publisher().publish(request_for(w, "A", questions=questions))
    assert result.action == "updated" and result.page_id == page["id"]
    assert len(w.gateway.pages) == 2 and page["hr_decision"] == "보류"


async def test_versions_are_not_compared_apart_from_the_body():
    w, out = await finished_batch(apps="A")
    # A new selection policy version is printed in section 08, so the body changes.
    request = request_for(w, "A", selection_version="selection-v9")
    assert "selection-v9" in request.markdown
    assert (await w.publisher().publish(request)).action == "updated"


async def test_a_lost_create_response_is_recovered_by_the_lookup():
    w, out = await finished_batch(apps="A")
    request = request_for(w, "A")
    w.gateway.pages.clear()
    w.gateway.lose_create = {"A"}
    publisher = w.publisher()
    with pytest.raises(TimeoutError):
        await publisher.publish(request)
    result = await publisher.publish(request)  # the step is retried
    assert result.action == "unchanged"  # found by batch + application ID
    assert len(w.gateway.pages) == 1


async def test_a_half_written_card_is_rewritten_on_the_next_publish():
    w, out = await finished_batch(apps="A")
    request = request_for(w, "A", questions=[])
    w.gateway.break_body = {"A"}
    with pytest.raises(ConnectionError):
        await w.publisher().publish(request)
    page = w.gateway.by_app("A")
    assert page["hash"] == ""  # the hash is written last
    assert (await w.publisher().publish(request)).action == "updated"
    assert page["markdown"] == request.markdown and page["hash"] == request.content_hash


async def test_a_failed_create_leaves_a_card_the_next_publish_completes():
    w, out = await finished_batch(apps="A")
    request = request_for(w, "A")
    w.gateway.pages.clear()
    w.gateway.break_body = {"A"}
    with pytest.raises(ConnectionError):
        await w.publisher().publish(request)
    assert (await w.publisher().publish(request)).action == "updated"
    assert len(w.gateway.pages) == 1


async def test_duplicate_cards_are_reported_not_deleted():
    w, out = await finished_batch(apps="A")
    request = request_for(w, "A")
    page = w.gateway.by_app("A")
    w.gateway.pages["copy"] = page | {"id": "copy"}
    with pytest.raises(RuntimeError, match="duplicate_cards"):
        await w.publisher().publish(request)
    assert len(w.gateway.pages) == 2


async def test_reselection_keeps_excluded_cards_and_reuses_them_when_included_again():
    w, out = await finished_batch()
    publisher = w.publisher()
    b = w.gateway.by_app("B")
    b["hr_decision"] = "면접 진행"

    result = await publisher.reconcile_selection(
        SelectionSyncRequest(batch_id="b1", selected=["A"])
    )
    assert [(c.application_id, c.selected) for c in result.changed] == [("B", False)]
    assert b["selected"] is False and b["hr_decision"] == "면접 진행"
    assert len(w.gateway.pages) == 2  # the excluded card stays for HR history

    # Included again: the same page, 현재 선별 back on through publish.
    again = await publisher.publish(request_for(w, "B"))
    assert again.action == "updated" and again.page_id == b["id"]
    assert b["selected"] is True and b["hr_decision"] == "면접 진행"


async def test_other_batches_are_left_alone():
    w, out = await finished_batch(apps="A")
    w.gateway.by_app("A")["batch"] = "other"
    result = await w.publisher().reconcile_selection(
        SelectionSyncRequest(batch_id="b1", selected=[])
    )
    assert result.changed == []


async def test_each_salary_status_is_a_different_body_without_amounts():
    w, out = await finished_batch(apps="A")
    card = w.gateway.by_app("A")["card"]
    hashes = set()
    for status in ("success", "failed", "not_applicable"):
        variant = with_salary_status(card, status)
        body = render_card(variant)
        hashes.add(content_hash(body))
        if status == "success":
            for amount in (card.result.salary.low, card.result.salary.high):
                assert str(amount) not in body
    assert len(hashes) == 3  # a status change is a card change
