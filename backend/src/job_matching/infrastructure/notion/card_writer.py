"""Server-side card writes (runs inside the Notion MCP server, holds the token).

Inputs arrive already mapped (properties and blocks, mapper.py) and are
checked here again, so even a faulty client cannot write HR properties, set
the HR decision to anything but its default, or send other block types:
- create: automatic properties + the HR decision default, page frame, body
- update: automatic properties only; the automatic body region is rewritten
- selection: the three selection properties only
The body region runs from the anchor heading to the first divider after it;
blocks after it (the HR memo) are never touched. A card whose anchor or
divider is gone is refused (``card_layout_changed``), never guessed at.
Duplicate card keys are reported (``duplicate_cards``), never deleted.
"""

from typing import Any

from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion import mapper, schema
from job_matching.infrastructure.notion.rest import (
    NotionAPIError,
    NotionWriteClient,
    notion_id,
)

MAX_CHILDREN = 100  # per append request
BLOCK_TYPES = frozenset(
    {"heading_2", "heading_3", "paragraph", "bulleted_list_item", "quote", "table"}
)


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
    def __init__(self, client: NotionWriteClient, data_source_id: str) -> None:
        self._client = client
        self._source = notion_id(data_source_id)

    async def find(self, card_key: str) -> dict[str, str] | None:
        data = await self._client.query_data_source(
            self._source,
            {
                "filter": {
                    "property": schema.CARD_KEY,
                    "rich_text": {"equals": card_key},
                },
                "page_size": 2,
            },
        )
        pages = data.get("results") or []
        if len(pages) > 1:
            raise NotionAPIError(None, "duplicate_cards")
        return _ref(pages[0]) if pages else None

    async def create(
        self, properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> dict[str, str]:
        check_create_properties(properties)
        check_blocks(blocks)
        page = await self._client.create_page(
            {
                "parent": {"type": "data_source_id", "data_source_id": self._source},
                "properties": properties,
                "children": mapper.page_frame(),
            }
        )
        ref = _ref(page)
        await self._write_body(ref["page_id"], blocks)
        return ref

    async def update(
        self, page_id: str, properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> dict[str, str]:
        check_properties(properties, allowed=schema.AUTOMATIC)
        check_blocks(blocks)
        page = await self._client.update_page(
            notion_id(page_id), {"properties": properties}
        )
        await self._write_body(notion_id(page_id), blocks)
        return _ref(page)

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


def _ref(page: dict[str, Any]) -> dict[str, str]:
    page_id, url = page.get("id"), page.get("url")
    if not isinstance(page_id, str) or not isinstance(url, str):
        raise NotionAPIError(None, "invalid_page")
    return {"page_id": notion_id(page_id), "url": url}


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
    client: NotionWriteClient, database_id: str, *, confirm: bool
) -> schema.SchemaDiff:
    """Add missing properties and options, then check again.

    Needs ``confirm=True`` (an explicit, approved run). Never deletes or
    retypes; refuses when a property has the wrong type.
    """
    if not confirm:
        raise BoundaryError("Schema changes need explicit confirmation")
    source_id, diff = await check_schema(client, database_id)
    if diff.ok:
        return diff
    await client.update_data_source(source_id, schema.update_payload(diff))
    return (await check_schema(client, database_id))[1]
