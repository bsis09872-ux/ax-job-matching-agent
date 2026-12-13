"""Notion MCP server: read-only connection and schema checks.

The server is the only process that holds the Notion integration token; MCP
clients see neither the token nor the database ID. Tools never create, change
or delete Notion content. Responses carry the integration name, an access flag
and property names/types only, never page content.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from job_matching.infrastructure.notion.rest import NotionAPIError, NotionRestClient

SERVER_NAME = "job-matching-notion"
CHECK_CONNECTION = "check_connection"
DESCRIBE_TARGET = "describe_target"
NO_ACCESS = frozenset({403, 404})

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)


class ConnectionResult(BaseModel):
    integration: str
    target_accessible: bool


class TargetSchema(BaseModel):
    properties: dict[str, str]


def _tool_error(exc: NotionAPIError) -> ToolError:
    return ToolError(f"Notion API error (status={exc.status}, code={exc.code})")


def create_server(
    token: str,
    database_id: str,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> MCPServer:
    def rest() -> NotionRestClient:
        extra: dict[str, Any] = {} if sleep is None else {"sleep": sleep}
        return NotionRestClient(token, transport=transport, **extra)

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

    return server
