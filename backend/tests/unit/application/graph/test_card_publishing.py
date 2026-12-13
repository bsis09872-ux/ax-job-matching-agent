"""Card publishing rules (design v2 §6) on a fake card database and memory records."""

import asyncio
from datetime import timedelta

import graph_support as s
import pytest

from job_matching.application.cards.interim import InterimCardRenderer
from job_matching.application.cards.models import SelectionSyncRequest, card_key
from job_matching.application.cards.publishing import (
    CardBusy,
    CardPublishingService,
    content_hash,
    prepare_request,
)
from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.use_cases.batch import start_batch
from job_matching.infrastructure.publishing.memory import InMemoryPublishRecordStore

pytestmark = pytest.mark.asyncio

RENDERER = InterimCardRenderer()


async def finished_batch(apps="AB"):
    """Run a small batch once and return (world, final state)."""
    w = s.World()
    for i in apps:
        w.documents.files[f"{i}-resume"] = s.document(*s.STRONG)
    graph = build_batch_graph(w.deps(), s.SETTINGS, checkpointer=s.memory_saver())
    out = await start_batch(graph, s.bundle(), "b1", [s.application(i) for i in apps])
    return w, out


def request_for(w, out, app_id, *, revision, selected=True, **card_update):
    card = w.gateway.by_app(app_id)["card"].model_copy(update=card_update)
    return prepare_request(
        card,
        RENDERER,
        results_version=out["results_version"],
        revision=revision,
        selected=selected,
    )


async def test_same_content_is_unchanged_and_makes_no_notion_call():
    w, out = await finished_batch()
    calls = len(w.gateway.calls)
    result = await w.publisher().publish(request_for(w, out, "A", revision=1))
    assert result.action == "unchanged"
    assert len(w.gateway.calls) == calls


async def test_changed_content_updates_the_same_page_and_keeps_hr_values():
    w, out = await finished_batch()
    page = w.gateway.by_app("A")
    page["hr_decision"] = "보류"
    questions = [*page["card"].questions, *page["card"].questions]
    result = await w.publisher().publish(
        request_for(w, out, "A", revision=2, questions=questions)
    )
    assert result.action == "updated" and result.page_id == page["id"]
    assert len(w.gateway.pages) == 2 and page["hr_decision"] == "보류"


async def test_a_new_selection_version_updates_even_with_the_same_content():
    w, out = await finished_batch()
    request = request_for(w, out, "A", revision=2, selection_version="v2@x")
    assert request.content_hash == request_for(w, out, "A", revision=2).content_hash
    assert (await w.publisher().publish(request)).action == "updated"


async def test_an_older_revision_never_overwrites_a_newer_one():
    w, out = await finished_batch()
    publisher = w.publisher()
    await publisher.publish(
        request_for(w, out, "A", revision=3, selection_version="v3@x")
    )
    calls = len(w.gateway.calls)
    old = await publisher.publish(request_for(w, out, "A", revision=2))
    assert old.action == "stale" and len(w.gateway.calls) == calls
    assert w.gateway.by_app("A")["selection_version"] == "v3@x"


async def test_unchanged_publish_still_raises_the_revision_floor():
    w, out = await finished_batch()
    publisher = w.publisher()
    assert (
        await publisher.publish(request_for(w, out, "A", revision=5))
    ).action == "unchanged"
    assert (await w.records.get("b1:A")).revision == 5
    assert (
        await publisher.publish(request_for(w, out, "A", revision=4))
    ).action == "stale"


async def test_a_lost_create_response_is_recovered_by_card_key():
    w, out = await finished_batch(apps="A")
    w.gateway.pages.clear()
    w.records = InMemoryPublishRecordStore("local")
    w.gateway.lose_create = {"A"}
    publisher = w.publisher()
    request = request_for_card(out, "A")
    with pytest.raises(TimeoutError):
        await publisher.publish(request)
    assert (await w.records.get("b1:A")).status == "failed"
    result = await publisher.publish(request)  # the step is retried
    assert result.action == "updated"  # found by key, not created twice
    assert len(w.gateway.pages) == 1


def request_for_card(out, app_id):
    from job_matching.application.graph.batch import build_card

    return prepare_request(
        build_card(out, app_id),
        RENDERER,
        results_version=out["results_version"],
        revision=1,
    )


async def test_a_failed_update_is_redone_on_the_next_publish():
    w, out = await finished_batch()
    publisher = w.publisher()
    request = request_for(w, out, "A", revision=2, selection_version="v2@x")
    w.gateway.fail = {"A"}
    with pytest.raises(ConnectionError):
        await publisher.publish(request)
    record = await w.records.get("b1:A")
    assert record.status == "failed" and record.selection_version != "v2@x"
    w.gateway.fail = set()
    assert (await publisher.publish(request)).action == "updated"


async def test_concurrent_publishers_of_one_card_do_not_both_write():
    w, out = await finished_batch(apps="A")
    w.gateway.pages.clear()
    w.records = InMemoryPublishRecordStore("local")
    request = request_for_card(out, "A")
    create = w.gateway.create

    async def slow_create(req):
        await asyncio.sleep(0)  # let the other publisher run meanwhile
        return await create(req)

    w.gateway.create = slow_create
    results = await asyncio.gather(
        w.publisher().publish(request),
        w.publisher().publish(request),
        return_exceptions=True,
    )
    assert sum(isinstance(r, CardBusy) for r in results) == 1
    assert len(w.gateway.pages) == 1


async def test_a_crashed_claim_is_taken_over_after_the_lease():
    w, out = await finished_batch(apps="A")
    w.gateway.pages.clear()
    w.records = InMemoryPublishRecordStore("local")
    request = request_for_card(out, "A")
    w.gateway.fail = {"A"}

    # Simulate a crash: the claim stays "creating".
    class Dying(Exception):
        pass

    async def die(_request):
        raise Dying

    w.gateway.create = die
    with pytest.raises(Dying):
        await w.publisher().publish(request)
    record = await w.records.get("b1:A")
    await w.records.replace(record, record.model_copy(update={"status": "creating"}))
    del w.gateway.create
    w.gateway.fail = set()
    with pytest.raises(CardBusy):
        await w.publisher().publish(request)  # still inside the lease
    late = CardPublishingService(
        w.gateway, w.records, lease=timedelta(0), clock=s.clock
    )
    assert (await late.publish(request)).action == "created"


async def test_reselection_keeps_excluded_cards_and_reuses_them_when_included_again():
    w, out = await finished_batch()
    publisher = w.publisher()
    a, b = w.gateway.by_app("A"), w.gateway.by_app("B")
    b["hr_decision"] = "면접 진행"

    only_a = SelectionSyncRequest(
        batch_id="b1", selection_version="v2@x", selected=["A"], revision=2
    )
    result = await publisher.reconcile_selection(only_a)
    assert [(c.application_id, c.selected) for c in result.changed] == [
        ("A", True),
        ("B", False),
    ]
    assert b["selected"] is False and b["hr_decision"] == "면접 진행"
    assert len(w.gateway.pages) == 2  # the excluded card stays for HR history

    both = only_a.model_copy(
        update={"selected": ["A", "B"], "selection_version": "v3@x", "revision": 3}
    )
    result = await publisher.reconcile_selection(both)
    assert b["selected"] is True and b["id"] in w.gateway.pages
    assert a["selection_version"] == "v3@x"

    stale = await publisher.reconcile_selection(only_a)  # revision 2 < 3
    assert stale.changed == [] and set(stale.stale) == {"b1:A", "b1:B"}
    assert b["selected"] is True


async def test_card_keys_do_not_collide():
    assert card_key("a:b", "c") != card_key("a", "b:c")
    assert card_key("b1", "A") == "b1:A"


async def test_content_hash_ignores_selection_but_follows_the_salary_reference():
    w, out = await finished_batch(apps="A")
    card = w.gateway.by_app("A")["card"]
    markdown = RENDERER.render(card)
    base = content_hash(card, markdown, RENDERER.version)
    moved = card.model_copy(update={"selection_version": "other"})
    assert content_hash(moved, RENDERER.render(moved), RENDERER.version) == base
    no_salary = card.model_copy(
        update={"result": card.result.model_copy(update={"salary": None})}
    )
    assert content_hash(no_salary, RENDERER.render(no_salary), RENDERER.version) != base
    assert content_hash(card, markdown, "interim-2") != base


async def test_interim_body_has_eight_sections_and_no_band_amounts():
    w, out = await finished_batch(apps="A")
    card = w.gateway.by_app("A")["card"]
    body = RENDERER.render(card)
    for n in range(1, 9):
        assert f"## 0{n}." in body
    assert card.result.salary is not None
    for amount in (card.result.salary.low, card.result.salary.high):
        assert str(amount) not in body and f"{amount:,}" not in body
    assert "선별 버전" not in body and s.PHONE not in body


async def test_applicant_text_cannot_open_markdown_blocks():
    w, out = await finished_batch(apps="A")
    card = w.gateway.by_app("A")["card"]
    sneaky = card.model_copy(
        update={
            "application": card.application.model_copy(
                update={"name": "X\n## 가짜 | 칸"}
            )
        }
    )
    body = RENDERER.render(sneaky)
    assert "\n## 가짜" not in body


async def test_card_shows_each_final_salary_status_without_amounts():
    from job_matching.domain.state import EvaluationResult

    w, out = await finished_batch(apps="A")
    card = w.gateway.by_app("A")["card"]
    texts, hashes = {}, set()
    for status in ("success", "failed", "not_applicable"):
        data = card.result.model_dump()
        if status != "success":
            data |= {"salary": None, "salary_status": status}
        variant = card.model_copy(
            update={"result": EvaluationResult.model_validate(data)}
        )
        body = RENDERER.render(variant)
        texts[status] = body.split("## 07. 보상 참고\n")[1].split("\n")[0]
        hashes.add(content_hash(variant, body, RENDERER.version))
    assert texts["success"].startswith("보상 참고 조회 완료")
    assert texts["failed"].startswith("보상 참고 조회 실패")
    assert texts["not_applicable"].startswith("희망 기본급 또는 경력 연차")
    assert len(hashes) == 3  # a status change is a card change


async def test_requests_of_one_revision_are_written_in_turn_never_together():
    w, out = await finished_batch(apps="A")
    first = request_for(w, out, "A", revision=2, selection_version="v2@x")
    second = request_for(w, out, "A", revision=2, selection_version="v2@y")
    update = w.gateway.update

    async def slow_update(page_id, req):
        await asyncio.sleep(0)
        return await update(page_id, req)

    w.gateway.update = slow_update
    results = await asyncio.gather(
        w.publisher().publish(first),
        w.publisher().publish(second),
        return_exceptions=True,
    )
    assert sum(isinstance(r, CardBusy) for r in results) == 1  # CAS lets one in
    assert [c for c in w.gateway.calls if c[0] == "update"] == [("update", "A")]
    # A tie is not stale: the retried step writes its content next.
    assert (await w.publisher().publish(second)).action in {"updated", "unchanged"}
    assert w.gateway.by_app("A")["selection_version"] == "v2@y"


async def test_a_worker_whose_lease_was_taken_over_flags_the_card_for_a_rewrite():
    w, out = await finished_batch(apps="A")
    slow = request_for(w, out, "A", revision=2, selection_version="v2@slow")
    new = request_for(w, out, "A", revision=2, selection_version="v2@new")
    taker = CardPublishingService(
        w.gateway, w.records, lease=timedelta(0), clock=s.clock
    )
    update = w.gateway.update
    nested = []

    async def late_update(page_id, req):
        if not nested:  # the slow worker: the lease runs out mid-call
            nested.append(None)
            nested[0] = await taker.publish(new)
        return await update(page_id, req)

    w.gateway.update = late_update
    with pytest.raises(CardBusy):
        await w.publisher().publish(slow)
    assert nested[0].action == "updated"
    # The slow write landed last, so the page and the taker's record disagree.
    assert w.gateway.by_app("A")["selection_version"] == "v2@slow"
    assert (await w.records.get("b1:A")).status == "failed"

    w.gateway.update = update
    assert (await w.publisher().publish(new)).action == "updated"
    assert w.gateway.by_app("A")["selection_version"] == "v2@new"
    assert (await w.records.get("b1:A")).status == "published"


async def test_an_old_request_cannot_overwrite_after_losing_the_claim():
    w, out = await finished_batch(apps="A")
    old = request_for(w, out, "A", revision=2, selection_version="v2@x")
    newer = request_for(w, out, "A", revision=3, selection_version="v3@x")
    record = await w.records.get("b1:A")
    replace = w.records.replace

    async def newer_wins_first(current, new_record):
        # The newer request publishes between the old one's read and its claim.
        if new_record.revision == 2 and current == record:
            await w.publisher().publish(newer)
        return await replace(current, new_record)

    w.records.replace = newer_wins_first
    with pytest.raises(CardBusy):
        await w.publisher().publish(old)
    w.records.replace = replace
    assert (await w.publisher().publish(old)).action == "stale"  # on retry
    assert w.gateway.by_app("A")["selection_version"] == "v3@x"


async def test_hash_follows_what_the_card_shows():
    w, out = await finished_batch(apps="A")
    base = request_for(w, out, "A", revision=2)
    markdown = base.markdown
    page = w.gateway.by_app("A")["card"]
    # Every automatic Notion property is read from the card; the body from markdown.
    renamed = request_for(
        w,
        out,
        "A",
        revision=2,
        application=page.application.model_copy(update={"name": "다른 이름"}),
    )
    assert renamed.content_hash != base.content_hash
    assert renamed.markdown != markdown
