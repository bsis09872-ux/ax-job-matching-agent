"""Client adapter for the Notion MCP server (implements NotionWorkspace)."""

from typing import Any

import httpx2

from job_matching.application.ports import NotionStatus
from job_matching.infrastructure.mcp.client import (
    call_tool,
    check_endpoint,
    check_token,
    discover_tools,
    open_session,
)
from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion.server import (
    CHECK_CONNECTION,
    DESCRIBE_TARGET,
)

ALLOWED_TOOLS = frozenset({CHECK_CONNECTION, DESCRIBE_TARGET})


class NotionMCPClient:
    """One short session per call. Knows the MCP endpoint, never the Notion token."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = check_endpoint(url)
        self._token = check_token(token)
        self._transport = transport

    def __repr__(self) -> str:
        return f"NotionMCPClient(url={self._url!r})"

    async def _call(self, name: str) -> dict[str, Any]:
        async with open_session(
            self._url, self._token, transport=self._transport
        ) as session:
            tools = await discover_tools(session, ALLOWED_TOOLS)
            return await call_tool(session, tools, name, {})

    async def check_connection(self) -> NotionStatus:
        data = await self._call(CHECK_CONNECTION)
        integration, accessible = data.get("integration"), data.get("target_accessible")
        if not isinstance(integration, str) or not isinstance(accessible, bool):
            raise BoundaryError("Notion MCP returned an invalid connection status")
        return NotionStatus(integration=integration, target_accessible=accessible)

    async def describe_target(self) -> dict[str, str]:
        properties = (await self._call(DESCRIBE_TARGET)).get("properties")
        if not isinstance(properties, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in properties.items()
        ):
            raise BoundaryError("Notion MCP returned an invalid property schema")
        return dict(properties)
