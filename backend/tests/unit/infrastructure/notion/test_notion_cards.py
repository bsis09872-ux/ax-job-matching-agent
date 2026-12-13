"""Notion card mapping, schema checks, the card writer and the card MCP tools."""

import importlib.util
import json
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest

from job_matching.application.cards.models import SelectionSyncRequest
from job_matching.application.cards.publishing import (
    CardPublishingService,
    prepare_request,
)
from job_matching.infrastructure.mcp.errors import BoundaryError, MCPCallError
from job_matching.infrastructure.mcp.server import http_app
from job_matching.infrastructure.notion import mapper, schema
from job_matching.infrastructure.notion.blocks import markdown_to_blocks
from job_matching.infrastructure.notion.card_gateway import NotionMCPCardGateway
from job_matching.infrastructure.notion.card_writer import (
    CardWriter,
    apply_schema,
    check_schema,
)
from job_matching.infrastructure.notion.rest import NotionAPIError, NotionWriteClient
from job_matching.infrastructure.notion.server import (
    CARD_WRITE_TOOLS,
    CHECK_CARD_SCHEMA,
    create_server,
)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return sys.modules[name]


fake = _load("fake_notion_cards", Path(__file__).with_name("fake_notion_cards.py"))
support = _load(
    "graph_support", Path(__file__).parents[2] / "application" / "graph" / "support.py"
)

pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
MCP_TOKEN = "notion-mcp-test-token-" + "c" * 16
URL = "http://127.0.0.1:8102/mcp"


async def sample_request(**card_update):
    """A publish request for a synthetic, selected applicant."""
    from job_matching.application.graph.batch import build_batch_graph
    from job_matching.application.use_cases.batch import start_batch

    w = support.World()
    w.documents.files["A-resume"] = support.document(*support.STRONG)
    graph = build_batch_graph(
        w.deps(), support.SETTINGS, checkpointer=support.memory_saver()
    )
    await start_batch(graph, support.bundle(), "b1", [support.application("A")])
    card = w.gateway.by_app("A")["card"].model_copy(update=card_update)
    return prepare_request(card)


def full_schema() -> dict:
    return {
        p.name: {"type": p.type, p.type: {"options": [{"name": o} for o in p.options]}}
        for p in schema.CARD_PROPERTIES
    }


def writer(notion) -> CardWriter:
    return CardWriter(
        NotionWriteClient(fake.TOKEN, transport=notion.transport()),
        fake.DATA_SOURCE_ID,
        environment="dev",
    )


# ── mapping ─────────────────────────────────────────────


async def test_properties_follow_the_fifteen_property_design():
    request = await sample_request()
    auto = mapper.automatic_properties(request, lambda: NOW)
    assert set(auto) == schema.AUTOMATIC and len(auto) == 13
    assert len(schema.CARD_PROPERTIES) == 15 and schema.HR_OWNED == {
        "HR 결정",
        "HR 결정 사유",
    }
    assert not set(auto) & schema.HR_OWNED
    assert not {"카드 키", "선별 버전", "근거 커버리지"} & set(auto)  # v3 §3
    assert auto["이력서 원본"]["rich_text"][0]["text"]["content"] == "A-resume"
    assert auto["기준 확인율"] == {"number": request.card.result.score.coverage}
    assert auto["자동 내용 해시"]["rich_text"][0]["text"]["content"] == (
        request.content_hash
    )
    assert auto["현재 선별"] == {"checkbox": True}
    assert auto["발행 갱신일"] == {"date": {"start": NOW.isoformat()}}
    assert mapper.initial_hr_properties() == {"HR 결정": {"select": {"name": "미검토"}}}
    assert set(mapper.selection_properties(False, lambda: NOW)) == schema.SELECTION
    salary = request.card.result.salary
    assert str(salary.high) not in str(auto)  # no band amounts in properties


async def test_markdown_becomes_a_limited_set_of_blocks():
    blocks = markdown_to_blocks(
        "# 카드\n## 제목\n\n| 기준 | 사유 |\n|---|---|\n| C1 | a \\| b |\n- **굵게** 보통 \\| 끝\n> 인용\n문단\n"
        + "x" * 4500
    )
    kinds = [b["type"] for b in blocks]
    assert kinds == [
        "heading_1",
        "heading_2",
        "table",
        "bulleted_list_item",
        "quote",
        "paragraph",
        "paragraph",
    ]
    rows = blocks[2]["table"]["children"]
    assert [c[0]["text"]["content"] for c in rows[1]["table_row"]["cells"]] == [
        "C1",
        "a | b",
    ]
    bullet = blocks[3]["bulleted_list_item"]["rich_text"]
    assert bullet[0] == {
        "type": "text",
        "text": {"content": "굵게"},
        "annotations": {"bold": True},
    }
    assert bullet[1]["text"]["content"] == " 보통 | 끝"  # escaped pipe restored
    assert [
        len(t["text"]["content"]) for t in blocks[-1]["paragraph"]["rich_text"]
    ] == [2000, 2000, 500]


async def test_the_common_card_body_converts_with_its_eight_sections():
    blocks = mapper.automatic_blocks(await sample_request())
    assert blocks[0]["type"] == "heading_1"
    headings = [
        b["heading_2"]["rich_text"][0]["text"]["content"]
        for b in blocks
        if b["type"] == "heading_2"
    ]
    assert [h[:3] for h in headings] == [f"0{n}." for n in range(1, 9)]
    allowed = {"heading_1", "heading_2", "heading_3", "paragraph"}
    allowed |= {"bulleted_list_item", "quote", "table"}
    assert {b["type"] for b in blocks} <= allowed


# ── schema ──────────────────────────────────────────────


async def test_schema_diff_and_additive_plan():
    diff = schema.compare({"이름": {"type": "title", "title": {}}})
    assert len(diff.missing) == 14 and diff.appliable and not diff.ok
    payload = schema.update_payload(diff)["properties"]
    assert set(payload) == set(diff.missing)
    assert payload["HR 결정"] == {
        "select": {
            "options": [{"name": o} for o in ("미검토", "면접 진행", "보류", "미진행")]
        }
    }
    assert schema.compare(full_schema()).ok


async def test_wrong_types_and_a_renamed_title_block_the_apply_step():
    props = full_schema() | {"순위": {"type": "rich_text", "rich_text": {}}}
    props.pop("이름")
    props["Name"] = {"type": "title", "title": {}}
    diff = schema.compare(props)
    assert set(diff.wrong_type) == {"순위", "이름"} and not diff.appliable
    with pytest.raises(ValueError):
        schema.update_payload(diff)


async def test_missing_select_options_are_added_without_dropping_existing_ones():
    props = full_schema()
    props["HR 결정"] = {
        "type": "select",
        "select": {"options": [{"name": "미검토"}, {"name": "기타"}]},
    }
    diff = schema.compare(props)
    assert diff.missing_options == {"HR 결정": ["면접 진행", "보류", "미진행"]}
    options = schema.update_payload(diff)["properties"]["HR 결정"]["select"]["options"]
    assert [o["name"] for o in options] == [
        "미검토",
        "기타",
        "면접 진행",
        "보류",
        "미진행",
    ]


async def test_schema_check_is_read_only_and_apply_needs_confirmation():
    notion = fake.FakeCardNotion()
    client = NotionWriteClient(fake.TOKEN, transport=notion.transport())
    _, diff = await check_schema(client, fake.DATABASE_ID)
    assert not diff.ok and {r.method for r in notion.requests} == {"GET"}
    with pytest.raises(BoundaryError):
        await apply_schema(client, fake.DATABASE_ID, confirm=False, environment="dev")
    after = await apply_schema(
        client, fake.DATABASE_ID, confirm=True, environment="dev"
    )
    assert after.ok and set(notion.properties) == set(schema.BY_NAME)


# ── card writer ─────────────────────────────────────────


async def test_create_then_update_rewrites_only_the_automatic_region():
    notion = fake.FakeCardNotion(full_schema())
    w = writer(notion)
    request = await sample_request()
    props = (
        mapper.automatic_properties(request, lambda: NOW)
        | mapper.initial_hr_properties()
    )
    ref = await w.create(props, mapper.automatic_blocks(request))
    page = notion.pages[ref["page_id"]]
    texts = notion.body_texts(ref["page_id"])
    assert texts[0] == ("heading_2", mapper.ANCHOR)
    assert texts[-3:] == [("divider", ""), ("heading_2", "HR 메모"), ("paragraph", "")]

    # HR writes a decision and a memo.
    page["properties"]["HR 결정"] = {"select": {"name": "면접 진행"}}
    page["properties"]["HR 결정 사유"] = {"rich_text": [{"text": {"content": "좋음"}}]}
    memo = notion._add_block(
        {
            "type": "paragraph",
            "paragraph": {"rich_text": [{"text": {"content": "HR 메모 본문"}}]},
        }
    )
    page["children"].append(memo)

    newer = await sample_request(questions=[])
    await w.update(
        ref["page_id"],
        mapper.automatic_properties(newer, lambda: NOW),
        mapper.automatic_blocks(newer),
    )
    assert page["properties"]["HR 결정"] == {"select": {"name": "면접 진행"}}
    assert "HR 결정 사유" in page["properties"]
    texts = notion.body_texts(ref["page_id"])
    assert texts.count(("heading_2", mapper.ANCHOR)) == 1
    assert ("paragraph", "HR 메모 본문") == texts[-1]
    assert texts.count(("bulleted_list_item", "없음")) == 2  # no questions
    assert page["properties"]["자동 내용 해시"]["rich_text"][0]["text"]["content"] == (
        newer.content_hash
    )
    # The rewrite is repeatable (a half-done update heals on the next one).
    await w.update(
        ref["page_id"],
        mapper.automatic_properties(newer, lambda: NOW),
        mapper.automatic_blocks(newer),
    )
    assert notion.body_texts(ref["page_id"]) == texts


async def test_the_writer_refuses_hr_values_and_unknown_blocks():
    notion = fake.FakeCardNotion(full_schema())
    w = writer(notion)
    request = await sample_request()
    auto = mapper.automatic_properties(request, lambda: NOW)
    with pytest.raises(BoundaryError):
        await w.update("0" * 32, auto | {"HR 결정": {"select": {"name": "보류"}}}, [])
    with pytest.raises(BoundaryError):
        await w.create(auto | {"HR 결정": {"select": {"name": "면접 진행"}}}, [])
    with pytest.raises(BoundaryError):
        await w.create(auto, [{"type": "embed", "embed": {"url": "https://x"}}])
    with pytest.raises(BoundaryError):
        await w.set_selection("0" * 32, {"순위": {"number": 1}})
    assert not notion.pages


async def test_a_changed_layout_and_duplicate_keys_are_reported_not_fixed():
    notion = fake.FakeCardNotion(full_schema())
    w = writer(notion)
    request = await sample_request()
    props = mapper.automatic_properties(request, lambda: NOW)
    ref = await w.create(props, mapper.automatic_blocks(request))
    notion.pages[ref["page_id"]]["children"].pop(0)  # someone deleted the anchor
    with pytest.raises(NotionAPIError, match="card_layout_changed"):
        await w.update(ref["page_id"], props, [])
    await w.create(props, [])  # a second page for the same batch and application
    with pytest.raises(NotionAPIError, match="duplicate_cards"):
        await w.find("b1", "A")
    with pytest.raises(NotionAPIError, match="duplicate_cards"):
        await w.list_batch("b1")
    assert len(notion.pages) == 2


async def test_creates_are_not_retried_blindly_but_reads_are():
    notion = fake.FakeCardNotion(full_schema())
    client = NotionWriteClient(fake.TOKEN, transport=notion.transport(), sleep=_no_wait)
    notion.fail[("POST", "/v1/pages")] = [502]
    with pytest.raises(NotionAPIError):
        await client.create_page({"parent": {}, "properties": {}})
    notion.fail[("GET", "/v1/databases/.*")] = [503]
    assert await client.retrieve_database(fake.DATABASE_ID)


async def _no_wait(_seconds):
    return None


# ── MCP tools and the client gateway ────────────────────


@asynccontextmanager
async def mcp(notion, *, card_writes):
    server = create_server(
        fake.TOKEN,
        fake.DATABASE_ID,
        transport=notion.transport(),
        card_writes=card_writes,
        environment="dev",
    )
    app = http_app(server, token=MCP_TOKEN, host="127.0.0.1")
    async with app.app.router.lifespan_context(app.app):
        yield httpx2.ASGITransport(app=app), server


async def test_card_write_tools_exist_only_when_enabled():
    notion = fake.FakeCardNotion()
    async with mcp(notion, card_writes=False) as (transport, server):
        names = {t.name for t in await server.list_tools()}
        assert CHECK_CARD_SCHEMA in names and not names & CARD_WRITE_TOOLS
        gateway = NotionMCPCardGateway(URL, MCP_TOKEN, transport=transport)
        with pytest.raises((BoundaryError, MCPCallError)):
            await gateway.find("b1", "A")
    assert {r.method for r in notion.requests} <= {"GET"}


async def test_publishing_end_to_end_through_mcp_on_a_fake_database():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        gateway = NotionMCPCardGateway(
            URL, MCP_TOKEN, transport=transport, clock=lambda: NOW
        )
        service = CardPublishingService(gateway)
        request = await sample_request()
        created = await service.publish(request)
        assert created.action == "created" and len(notion.pages) == 1
        assert (await service.publish(request)).action == "unchanged"
        page = notion.pages[created.page_id]
        page["properties"]["HR 결정"] = {"select": {"name": "보류"}}

        newer = await sample_request(questions=[])
        assert (await service.publish(newer)).action == "updated"
        assert page["properties"]["HR 결정"] == {"select": {"name": "보류"}}

        from job_matching.application.cards.models import SelectionSyncRequest

        sync = SelectionSyncRequest(batch_id="b1", selected=[])
        result = await service.reconcile_selection(sync)
        assert [c.selected for c in result.changed] == [False]
        assert page["properties"]["현재 선별"] == {"checkbox": False}
        assert len(notion.pages) == 1


async def test_a_lost_create_response_is_recovered_through_mcp():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        gateway = NotionMCPCardGateway(
            URL, MCP_TOKEN, transport=transport, clock=lambda: NOW
        )
        service = CardPublishingService(gateway)
        request = await sample_request()
        # The page is made but the body append fails: the call errors after creation.
        notion.fail[("PATCH", r"/v1/blocks/\w+/children")] = [500]
        with pytest.raises(MCPCallError):
            await service.publish(request)
        assert len(notion.pages) == 1
        hash_prop = next(iter(notion.pages.values()))["properties"]["자동 내용 해시"]
        assert hash_prop["rich_text"] == []  # empty hash: not current
        result = await service.publish(request)
        assert result.action == "updated" and len(notion.pages) == 1
        texts = notion.body_texts(result.page_id)
        assert texts.count(("heading_2", mapper.ANCHOR)) == 1 and len(texts) > 10


# ── publishing rules on the fake database (card design v3 §6) ──


def _writes(requests: list[httpx2.Request]) -> list[httpx2.Request]:
    """Requests that change Notion (a data source query is a read)."""
    return [
        r
        for r in requests
        if r.method in ("PATCH", "DELETE")
        or (r.method == "POST" and not r.url.path.endswith("/query"))
    ]


async def test_an_unchanged_card_is_not_written_again():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        gateway = NotionMCPCardGateway(
            URL, MCP_TOKEN, transport=transport, clock=lambda: NOW
        )
        service = CardPublishingService(gateway)
        request = await sample_request()
        await service.publish(request)
        before = len(notion.requests)
        result = await service.publish(request)
    assert result.action == "unchanged" and result.content_hash == request.content_hash
    assert not _writes(notion.requests[before:])


async def test_one_batch_and_application_key_never_gets_a_second_page():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        request = await sample_request()
        first = await CardPublishingService(
            NotionMCPCardGateway(URL, MCP_TOKEN, transport=transport, clock=lambda: NOW)
        ).publish(request)
        # A fresh gateway and service (BatchState.cards lost) and a changed body.
        again = CardPublishingService(
            NotionMCPCardGateway(URL, MCP_TOKEN, transport=transport, clock=lambda: NOW)
        )
        newer = await sample_request(questions=[])
        updated = await again.publish(newer)
        assert (await again.publish(request)).action == "updated"
    assert updated.action == "updated" and updated.page_id == first.page_id
    assert len(notion.pages) == 1
    creates = [
        r for r in notion.requests if r.method == "POST" and r.url.path == "/v1/pages"
    ]
    assert len(creates) == 1


async def test_updates_never_send_or_overwrite_hr_owned_values():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        service = CardPublishingService(
            NotionMCPCardGateway(URL, MCP_TOKEN, transport=transport, clock=lambda: NOW)
        )
        created = await service.publish(await sample_request())
        page = notion.pages[created.page_id]
        # HR fills in its two properties and a memo below the HR heading.
        decision = {"select": {"name": "면접 진행"}}
        reason = {"rich_text": [{"text": {"content": "합성 사유"}}]}
        page["properties"]["HR 결정"] = decision
        page["properties"]["HR 결정 사유"] = reason
        memo = notion._add_block(
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"text": {"content": "합성 메모"}}]},
            }
        )
        page["children"].append(memo)
        before = len(notion.requests)

        assert (await service.publish(await sample_request(questions=[]))).action == (
            "updated"
        )
        await service.reconcile_selection(
            SelectionSyncRequest(batch_id="b1", selected=[])
        )

    assert page["properties"]["HR 결정"] == decision
    assert page["properties"]["HR 결정 사유"] == reason
    assert memo in page["children"] and notion.body_texts(created.page_id)[-1] == (
        "paragraph",
        "합성 메모",
    )
    page_writes = [
        json.loads(r.content)
        for r in _writes(notion.requests[before:])
        if r.url.path.startswith("/v1/pages/")
    ]
    assert page_writes and all(
        not set(body["properties"]) & schema.HR_OWNED for body in page_writes
    )


async def test_a_reselected_card_with_the_same_body_is_rewritten_and_selected():
    notion = fake.FakeCardNotion(full_schema())
    async with mcp(notion, card_writes=True) as (transport, _):
        service = CardPublishingService(
            NotionMCPCardGateway(URL, MCP_TOKEN, transport=transport, clock=lambda: NOW)
        )
        request = await sample_request()
        created = await service.publish(request)
        await service.reconcile_selection(
            SelectionSyncRequest(batch_id="b1", selected=[])
        )
        page = notion.pages[created.page_id]
        assert page["properties"]["현재 선별"] == {"checkbox": False}
        result = await service.publish(request)
    assert result.action == "updated" and result.page_id == created.page_id
    assert page["properties"]["현재 선별"] == {"checkbox": True}
    assert len(notion.pages) == 1


async def test_apply_adds_options_and_keeps_existing_ones_unchanged():
    existing = [{"id": "opt1", "name": "기타", "color": "red"}]
    props = {
        "이름": {"type": "title", "title": {}},
        "HR 결정": {"type": "select", "select": {"options": existing}},
    }
    notion = fake.FakeCardNotion(props)
    client = NotionWriteClient(fake.TOKEN, transport=notion.transport())
    after = await apply_schema(
        client, fake.DATABASE_ID, confirm=True, environment="dev"
    )
    (patch,) = [r for r in notion.requests if r.method == "PATCH"]
    sent = json.loads(patch.content)["properties"]
    assert set(sent) == set(schema.BY_NAME) - {"이름"}
    assert sent["HR 결정"]["select"]["options"] == existing + [
        {"name": o} for o in ("미검토", "면접 진행", "보류", "미진행")
    ]
    assert after.ok
    # Nothing left to add: a second run sends no PATCH.
    await apply_schema(client, fake.DATABASE_ID, confirm=True, environment="dev")
    assert len([r for r in notion.requests if r.method == "PATCH"]) == 1


async def test_apply_refuses_a_wrong_type_before_writing():
    props = {"이름": {"type": "title", "title": {}}, "순위": {"type": "rich_text"}}
    notion = fake.FakeCardNotion(props)
    client = NotionWriteClient(fake.TOKEN, transport=notion.transport())
    with pytest.raises(BoundaryError):
        await apply_schema(client, fake.DATABASE_ID, confirm=True, environment="dev")
    assert {r.method for r in notion.requests} == {"GET"}


async def test_the_plan_lists_names_and_types_in_design_order():
    props = full_schema()
    props.pop("트랙")
    props["순위"] = {"type": "rich_text", "rich_text": {}}
    props["HR 결정"] = {"type": "select", "select": {"options": [{"name": "미검토"}]}}
    items = schema.plan(schema.compare(props))
    assert [(i.action, i.name, i.type) for i in items] == [
        ("add", "트랙", "select"),
        ("blocked", "순위", "number"),
        ("add", "HR 결정", "select"),
    ]
    assert items[0].detail == "options: 신입, 경력"
    assert items[1].detail == "actual: rich_text"
    assert items[2].detail == "add options: 면접 진행, 보류, 미진행"
    assert schema.plan(schema.compare(full_schema())) == []


# ── PROD write lock and schema gate ──


async def test_prod_writes_are_locked_unless_explicitly_enabled():
    notion = fake.FakeCardNotion()
    client = NotionWriteClient(fake.TOKEN, transport=notion.transport())
    for environment in ("prod", None):
        with pytest.raises(BoundaryError, match="locked"):
            CardWriter(client, fake.DATA_SOURCE_ID, environment=environment)
        with pytest.raises(BoundaryError, match="locked"):
            await apply_schema(
                client, fake.DATABASE_ID, confirm=True, environment=environment
            )
        with pytest.raises(BoundaryError, match="locked"):
            create_server(
                fake.TOKEN, fake.DATABASE_ID, card_writes=True, environment=environment
            )
    assert notion.requests == []
    CardWriter(
        client, fake.DATA_SOURCE_ID, environment="prod", prod_writes_enabled=True
    )
    after = await apply_schema(
        client,
        fake.DATABASE_ID,
        confirm=True,
        environment="prod",
        prod_writes_enabled=True,
    )
    assert after.ok
    # Read-only tools need no environment.
    create_server(fake.TOKEN, fake.DATABASE_ID)


@pytest.mark.parametrize(
    "broken",
    [
        lambda props: props.pop("자동 내용 해시"),
        lambda props: props.update({"순위": {"type": "rich_text", "rich_text": {}}}),
    ],
    ids=["missing_property", "wrong_type"],
)
async def test_card_tools_refuse_a_mismatched_schema_without_writing(broken):
    props = full_schema()
    broken(props)
    notion = fake.FakeCardNotion(props)
    async with mcp(notion, card_writes=True) as (transport, server):
        with pytest.raises(Exception, match="schema does not match"):
            await server.call_tool(
                "find_card", {"batch_id": "b1", "application_id": "A"}
            )
        gateway = NotionMCPCardGateway(
            URL, MCP_TOKEN, transport=transport, clock=lambda: NOW
        )
        request = await sample_request()
        with pytest.raises(MCPCallError):
            await gateway.create(request)
        with pytest.raises(MCPCallError):
            await CardPublishingService(gateway).publish(request)
        with pytest.raises(MCPCallError):
            await gateway.set_selection("0" * 32, selected=False)
    assert not _writes(notion.requests) and not notion.pages


async def test_missing_select_options_do_not_block_card_writes():
    props = full_schema()
    props["HR 결정"] = {"type": "select", "select": {"options": [{"name": "미검토"}]}}
    notion = fake.FakeCardNotion(props)
    async with mcp(notion, card_writes=True) as (transport, _):
        gateway = NotionMCPCardGateway(
            URL, MCP_TOKEN, transport=transport, clock=lambda: NOW
        )
        result = await CardPublishingService(gateway).publish(await sample_request())
    assert result.action == "created" and len(notion.pages) == 1
