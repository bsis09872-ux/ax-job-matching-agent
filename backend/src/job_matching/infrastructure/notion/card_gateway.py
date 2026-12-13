"""Client-side CardGateway over the Notion MCP server's card tools.

Maps a CardPublishRequest to Notion properties and blocks (mapper.py) and
sends only that public projection; the token and database ID stay in the
server. The environment (dev or prod) is the server's: one server, one target.
Not wired until the card schema is approved.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx2

from job_matching.application.cards.models import CardPublishRequest, PageRef
from job_matching.infrastructure.mcp.client import (
    call_tool,
    check_endpoint,
    check_token,
    discover_tools,
    open_session,
)
from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion import mapper
from job_matching.infrastructure.notion.server import (
    CARD_WRITE_TOOLS,
    CREATE_CARD,
    FIND_CARD,
    SET_CARD_SELECTION,
    UPDATE_CARD,
)


class NotionMCPCardGateway:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._url = check_endpoint(url)
        self._token = check_token(token)
        self._transport = transport
        self._clock = clock

    def __repr__(self) -> str:
        return f"NotionMCPCardGateway(url={self._url!r})"

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with open_session(
            self._url, self._token, transport=self._transport
        ) as session:
            tools = await discover_tools(session, CARD_WRITE_TOOLS)
            return await call_tool(session, tools, name, arguments)

    @staticmethod
    def _page(data: dict[str, Any]) -> PageRef:
        page_id, url = data.get("page_id"), data.get("url")
        if not isinstance(page_id, str) or not isinstance(url, str) or not page_id:
            raise BoundaryError("Notion MCP returned an invalid card page")
        return PageRef(page_id=page_id, url=url)

    async def find(self, card_key: str) -> PageRef | None:
        data = await self._call(FIND_CARD, {"card_key": card_key})
        return self._page(data) if data.get("found") else None

    async def create(self, request: CardPublishRequest) -> PageRef:
        properties = mapper.automatic_properties(request, self._clock)
        properties |= mapper.initial_hr_properties()
        return self._page(
            await self._call(
                CREATE_CARD,
                {"properties": properties, "blocks": mapper.automatic_blocks(request)},
            )
        )

    async def update(self, page_id: str, request: CardPublishRequest) -> PageRef:
        return self._page(
            await self._call(
                UPDATE_CARD,
                {
                    "page_id": page_id,
                    "properties": mapper.automatic_properties(request, self._clock),
                    "blocks": mapper.automatic_blocks(request),
                },
            )
        )

    async def set_selection(
        self, page_id: str, *, selected: bool, selection_version: str
    ) -> None:
        await self._call(
            SET_CARD_SELECTION,
            {
                "page_id": page_id,
                "properties": mapper.selection_properties(
                    selected, selection_version, self._clock
                ),
            },
        )
