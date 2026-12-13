"""Notion MCP server: connection and schema checks, and card writes when enabled.

The server is the only process that holds the Notion integration token; MCP
clients see neither the token nor the database ID. By default every tool is
read-only. Card write tools (find/list/create/update/set selection) are registered
only with ``card_writes=True``; wiring does not enable them before the card
schema is approved. Card writes also need the environment: DEV, or PROD with
``prod_writes_enabled=True`` (locked by default), and every card tool refuses
when the database schema lacks a property or has a wrong type. Write inputs are re-checked by CardWriter (automatic
properties only, HR values never written). Responses carry IDs, URLs, names,
types and schema differences only, never page content.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion.card_writer import (
    CardWriter,
    Environment,
    check_schema,
    check_schema_matches,
    check_writes_allowed,
)
from job_matching.infrastructure.notion.rest import (
    NotionAPIError,
    NotionRestClient,
    NotionWriteClient,
)

SERVER_NAME = "job-matching-notion"
CHECK_CONNECTION = "check_connection"
DESCRIBE_TARGET = "describe_target"
CHECK_CARD_SCHEMA = "check_card_schema"
FIND_CARD = "find_card"
LIST_BATCH_CARDS = "list_batch_cards"
CREATE_CARD = "create_card"
UPDATE_CARD = "update_card"
SET_CARD_SELECTION = "set_card_selection"
CARD_WRITE_TOOLS = frozenset(
    {FIND_CARD, LIST_BATCH_CARDS, CREATE_CARD, UPDATE_CARD, SET_CARD_SELECTION}
)
NO_ACCESS = frozenset({403, 404})

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)


class ConnectionResult(BaseModel):
    integration: str
    target_accessible: bool


class TargetSchema(BaseModel):
    properties: dict[str, str]


class CardSchemaCheck(BaseModel):
    ok: bool
    appliable: bool
    missing: list[str]
    wrong_type: dict[str, dict[str, str]]
    missing_options: dict[str, list[str]]


class CardPage(BaseModel):
    found: bool = True
    page_id: str = ""
    url: str = ""
    application_id: str = ""
    content_hash: str = ""
    selected: bool = False


class BatchCards(BaseModel):
    cards: list[CardPage]


def _tool_error(exc: NotionAPIError) -> ToolError:
    return ToolError(f"Notion API error (status={exc.status}, code={exc.code})")


def create_server(
    token: str,
    database_id: str,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    card_writes: bool = False,
    environment: Environment | None = None,
    prod_writes_enabled: bool = False,
) -> MCPServer:
    if card_writes:  # fail at start-up, not at the first write
        check_writes_allowed(environment, prod_writes_enabled=prod_writes_enabled)
    extra: dict[str, Any] = {} if sleep is None else {"sleep": sleep}

    def rest() -> NotionRestClient:
        return NotionRestClient(token, transport=transport, **extra)

    def writer_client() -> NotionWriteClient:
        return NotionWriteClient(token, transport=transport, **extra)

    server = MCPServer(
        SERVER_NAME,
        instructions="Read-only checks of the configured Notion card database.",
        log_level="WARNING",
    )

    @server.tool(
        name=CHECK_CONNECTION,
        description=(
            "Report the integration that answered and whether it can open the "
            "configured card database."
        ),
        annotations=READ_ONLY,
    )
    async def check_connection() -> ConnectionResult:
        async with rest() as client:
            try:
                me = await client.me()
            except NotionAPIError as exc:
                raise _tool_error(exc) from None
            name = me.get("name")
            if me.get("type") != "bot" or not isinstance(name, str):
                raise ToolError("Notion token does not belong to an integration")
            try:
                await client.retrieve_database(database_id)
            except NotionAPIError as exc:
                if exc.status in NO_ACCESS:
                    return ConnectionResult(integration=name, target_accessible=False)
                raise _tool_error(exc) from None
        return ConnectionResult(integration=name, target_accessible=True)

    @server.tool(
        name=DESCRIBE_TARGET,
        description=(
            "List property names and types of the card database's single data source."
        ),
        annotations=READ_ONLY,
    )
    async def describe_target() -> TargetSchema:
        async with rest() as client:
            try:
                database = await client.retrieve_database(database_id)
                sources = database.get("data_sources")
                if not isinstance(sources, list) or len(sources) != 1:
                    raise ToolError("Card database must have exactly one data source")
                source = await client.retrieve_data_source(sources[0].get("id", ""))
            except NotionAPIError as exc:
                raise _tool_error(exc) from None
        properties = source.get("properties")
        if not isinstance(properties, dict):
            raise ToolError("Data source has no property schema")
        return TargetSchema(
            properties={
                str(name): str(prop.get("type", "unknown"))
                for name, prop in properties.items()
                if isinstance(prop, dict)
            }
        )

    @server.tool(
        name=CHECK_CARD_SCHEMA,
        description=(
            "Dry-run: compare the card database schema with the card design "
            "(15 properties). Changes nothing."
        ),
        annotations=READ_ONLY,
    )
    async def check_card_schema() -> CardSchemaCheck:
        async with rest() as client:
            try:
                _, diff = await check_schema(client, database_id)
            except NotionAPIError as exc:
                raise _tool_error(exc) from None
            except BoundaryError as exc:
                raise ToolError(str(exc)) from None
        return CardSchemaCheck(appliable=diff.appliable, **diff.summary())

    if card_writes:
        _register_card_writes(
            server,
            writer_client,
            database_id,
            environment=environment,
            prod_writes_enabled=prod_writes_enabled,
        )
    return server


def _register_card_writes(
    server: MCPServer,
    client: Callable[[], NotionWriteClient],
    database_id: str,
    *,
    environment: Environment | None,
    prod_writes_enabled: bool,
) -> None:
    async def run(action):
        async with client() as c:
            try:
                source_id, diff = await check_schema(c, database_id)
                check_schema_matches(diff)
                writer = CardWriter(
                    c,
                    source_id,
                    environment=environment,
                    prod_writes_enabled=prod_writes_enabled,
                )
                return await action(writer)
            except NotionAPIError as exc:
                raise _tool_error(exc) from None
            except BoundaryError as exc:
                raise ToolError(str(exc)) from None

    @server.tool(
        name=FIND_CARD,
        description="Find the card of one batch ID and application ID.",
        annotations=READ_ONLY,
    )
    async def find_card(batch_id: str, application_id: str) -> CardPage:
        ref = await run(lambda w: w.find(batch_id, application_id))
        return CardPage(**ref) if ref else CardPage(found=False)

    @server.tool(
        name=LIST_BATCH_CARDS,
        description="List the cards of one batch ID (IDs, hash and selection only).",
        annotations=READ_ONLY,
    )
    async def list_batch_cards(batch_id: str) -> BatchCards:
        return BatchCards(
            cards=[CardPage(**c) for c in await run(lambda w: w.list_batch(batch_id))]
        )

    @server.tool(
        name=CREATE_CARD,
        description="Create a card: automatic properties, HR default, page frame and body.",
        annotations=WRITE,
    )
    async def create_card(
        properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> CardPage:
        return CardPage(**await run(lambda w: w.create(properties, blocks)))

    @server.tool(
        name=UPDATE_CARD,
        description="Rewrite a card's automatic properties and automatic body region.",
        annotations=WRITE,
    )
    async def update_card(
        page_id: str, properties: dict[str, Any], blocks: list[dict[str, Any]]
    ) -> CardPage:
        return CardPage(**await run(lambda w: w.update(page_id, properties, blocks)))

    @server.tool(
        name=SET_CARD_SELECTION,
        description="Set a card's current-selection properties only.",
        annotations=WRITE,
    )
    async def set_card_selection(page_id: str, properties: dict[str, Any]) -> CardPage:
        await run(lambda w: w.set_selection(page_id, properties))
        return CardPage(page_id=page_id)
