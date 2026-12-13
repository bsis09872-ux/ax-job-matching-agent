"""Server-side card writes (runs inside the Notion MCP server, holds the token).

Inputs arrive already mapped (properties and blocks, mapper.py) and are
checked here again, so even a faulty client cannot write HR properties, set
the HR decision to anything but its default, or send other block types:
- create: automatic properties (empty hash) + HR default, page frame, body,
  then the hash
- update: the automatic body region first, then the automatic properties
- selection: 현재 선별 and 발행 갱신일 only
The hash is written last, so a write that stops half-way leaves a card whose
hash does not match and the next publish rewrites it (card design v3 §6).
The body region runs from the anchor heading to the first divider after it;
blocks after it (the HR memo) are never touched. A card whose anchor or
divider is gone is refused (``card_layout_changed``), never guessed at.
Two cards with one batch ID + application ID are reported
(``duplicate_cards``), never deleted.
Writes run on DEV; PROD needs the separate ``prod_writes_enabled`` switch
(locked by default). The card tools refuse a database whose schema lacks a
property or has a wrong type (``check_schema_matches``) before writing.
"""

from typing import Any, Literal

from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion import mapper, schema
from job_matching.infrastructure.notion.rest import (
    NotionAPIError,
    NotionWriteClient,
    notion_id,
)

Environment = Literal["dev", "prod"]
MAX_CHILDREN = 100  # per append request
BLOCK_TYPES = frozenset(
    {
        "heading_1",
        "heading_2",
        "heading_3",
        "paragraph",
        "bulleted_list_item",
        "quote",
        "table",
    }
)


def check_writes_allowed(
    environment: Environment | None, *, prod_writes_enabled: bool = False
) -> None:
    """Writes run on DEV; on PROD only with the separate explicit enable.

    An unknown environment is locked too.
    """
    if environment == "dev":
        return
    if environment == "prod" and prod_writes_enabled is True:
        return
    raise BoundaryError("Notion writes are locked for this environment")


def check_schema_matches(diff: schema.SchemaDiff) -> None:
    """Card writes need every property with its type (options may be missing:
    Notion adds a select option on write)."""
    if diff.missing or diff.wrong_type:
        raise BoundaryError("Card schema does not match the card design")


def check_properties(properties: dict[str, Any], *, allowed: frozenset[str]) -> None:
    if not isinstance(properties, dict) or not set(properties) <= allowed:
        raise BoundaryError("Card properties outside the allowed set")


def check_create_properties(properties: dict[str, Any]) -> None:
    check_properties(properties, allowed=schema.AUTOMATIC | {"HR 결정"})
    if not schema.AUTOMATIC <= set(properties):
        raise BoundaryError("A new card needs every automatic property")
    if (
        "HR 결정" in properties
        and properties["HR 결정"] != mapper.initial_hr_properties()["HR 결정"]
    ):
        raise BoundaryError("The HR decision may only be initialised to its default")


def check_blocks(blocks: list[dict[str, Any]]) -> None:
    if not isinstance(blocks, list) or any(
        not isinstance(b, dict) or b.get("type") not in BLOCK_TYPES for b in blocks
    ):
        raise BoundaryError("Card body has unsupported blocks")


class CardWriter:
    def __init__(
        self,
        client: NotionWriteClient,
        data_source_id: str,
        *,
        environment: Environment | None,
        prod_writes_enabled: bool = False,
    ) -> None:
        check_writes_allowed(environment, prod_writes_enabled=prod_writes_enabled)
        self._client = client
        self._source = notion_id(data_source_id)

    async def _query(self, filters: list[dict[str, Any]], limit: int | None):
        pages, cursor = [], None
        while True:
            body: dict[str, Any] = {
                "filter": {"and": filters},
                "page_size": limit or 100,
            }
            if cursor:
                body["start_cursor"] = cursor
            data = await self._client.query_data_source(self._source, body)
            pages += data.get("results") or []
            if limit or not data.get("has_more"):
                return pages
            cursor = data.get("next_cursor")

    @staticmethod
    def _equals(name: str, value: str) -> dict[str, Any]:
        return {"property": name, "rich_text": {"equals": value}}

    async def find(self, batch_id: str, application_id: str) -> dict[str, Any] | None:
        pages = await self._query(
            [
                self._equals(schema.BATCH_ID, batch_id),
                self._equals(schema.APPLICATION_ID, application_id),
            ],
            limit=2,
        )
        if len(pages) > 1:
            raise NotionAPIError(None, "duplicate_cards")
        return _card(pages[0]) if pages else None

    async def list_batch(self, batch_id: str) -> list[dict[str, Any]]:
        cards = [
            _card(p)
            for p in await self._query(
                [self._equals(schema.BATCH_ID, batch_id)], limit=None
            )
        ]
        ids = [c["application_id"] for c in cards]
        if len(ids) != len(set(ids)):
            raise NotionAPIError(None, "duplicate_cards")
        return cards

    async def create(
        self, properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> dict[str, Any]:
        check_create_properties(properties)
        check_blocks(blocks)
        page = await self._client.create_page(
            {
                "parent": {"type": "data_source_id", "data_source_id": self._source},
                "properties": mapper.without_hash(properties),
                "children": mapper.page_frame(),
            }
        )
        page_id = _card(page)["page_id"]
        await self._write_body(page_id, blocks)
        automatic = {k: v for k, v in properties.items() if k in schema.AUTOMATIC}
        return _card(await self._client.update_page(page_id, {"properties": automatic}))

    async def update(
        self, page_id: str, properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> dict[str, Any]:
        check_properties(properties, allowed=schema.AUTOMATIC)
        if not schema.AUTOMATIC <= set(properties):
            raise BoundaryError("An update needs every automatic property")
        check_blocks(blocks)
        page_id = notion_id(page_id)
        await self._client.update_page(
            page_id, {"properties": mapper.without_hash(properties)}
        )
        await self._write_body(page_id, blocks)
        return _card(
            await self._client.update_page(page_id, {"properties": properties})
        )

    async def set_selection(self, page_id: str, properties: dict[str, Any]) -> None:
        check_properties(properties, allowed=schema.SELECTION)
        await self._client.update_page(notion_id(page_id), {"properties": properties})

    async def _children(self, page_id: str) -> list[dict[str, Any]]:
        blocks, cursor = [], None
        while True:
            data = await self._client.list_children(page_id, cursor)
            blocks += data.get("results") or []
            if not data.get("has_more"):
                return blocks
            cursor = data.get("next_cursor")

    async def _write_body(self, page_id: str, blocks: list[dict[str, Any]]) -> None:
        """Replace the automatic region. Safe to repeat after a partial failure."""
        children = await self._children(page_id)
        anchor = next((i for i, b in enumerate(children) if mapper.is_anchor(b)), None)
        if anchor is None:
            raise NotionAPIError(None, "card_layout_changed")
        region = []
        for block in children[anchor + 1 :]:
            if block.get("type") == "divider":
                break
            region.append(block)
        else:
            raise NotionAPIError(None, "card_layout_changed")
        for block in region:
            await self._client.delete_block(block["id"])
        after = children[anchor]["id"]
        for start in range(0, len(blocks), MAX_CHILDREN):
            data = await self._client.append_children(
                page_id, blocks[start : start + MAX_CHILDREN], after=after
            )
            added = data.get("results") or []
            if added:
                after = added[-1]["id"]


def _plain(prop: Any) -> str:
    if not isinstance(prop, dict):
        return ""
    items = prop.get(prop.get("type", ""), []) or []
    return "".join(
        t.get("plain_text") or t.get("text", {}).get("content", "")
        for t in items
        if isinstance(t, dict)
    )


def _card(page: dict[str, Any]) -> dict[str, Any]:
    """Page ID, URL and the three automatic values publishing compares."""
    page_id, url = page.get("id"), page.get("url")
    if not isinstance(page_id, str) or not isinstance(url, str):
        raise NotionAPIError(None, "invalid_page")
    props = page.get("properties") or {}
    selected = props.get(schema.CURRENT_SELECTION, {})
    return {
        "page_id": notion_id(page_id),
        "url": url,
        "application_id": _plain(props.get(schema.APPLICATION_ID)),
        "content_hash": _plain(props.get(schema.CONTENT_HASH)),
        "selected": bool(isinstance(selected, dict) and selected.get("checkbox")),
    }


async def check_schema(client, database_id: str) -> tuple[str, schema.SchemaDiff]:
    """(data source ID, diff) for the card database. Read-only: the dry-run."""
    database = await client.retrieve_database(database_id)
    sources = database.get("data_sources")
    if not isinstance(sources, list) or len(sources) != 1:
        raise BoundaryError("Card database must have exactly one data source")
    source_id = sources[0].get("id", "")
    source = await client.retrieve_data_source(source_id)
    return notion_id(source_id), schema.compare(source.get("properties") or {})


async def apply_schema(
    client: NotionWriteClient,
    database_id: str,
    *,
    confirm: bool,
    environment: Environment,
    prod_writes_enabled: bool = False,
) -> schema.SchemaDiff:
    """Add missing properties and missing select options, then check again.

    Needs ``confirm=True`` (an explicit, approved run) and, on PROD,
    ``prod_writes_enabled=True``. Never deletes, renames or retypes a property
    or an option; refuses when a property has the wrong type.
    """
    if not confirm:
        raise BoundaryError("Schema changes need explicit confirmation")
    check_writes_allowed(environment, prod_writes_enabled=prod_writes_enabled)
    source_id, diff = await check_schema(client, database_id)
    if not diff.appliable:
        raise BoundaryError("Card schema has properties of the wrong type")
    payload = schema.update_payload(diff)
    if not payload["properties"]:
        return diff
    await client.update_data_source(source_id, payload)
    return (await check_schema(client, database_id))[1]
