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

from job_matching.application.cards.models import CardPage, CardPublishRequest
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
    LIST_BATCH_CARDS,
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
    def _page(data: dict[str, Any]) -> CardPage:
        try:
            page = CardPage.model_validate(
                {k: data.get(k) for k in CardPage.model_fields}
            )
        except ValueError:
            raise BoundaryError("Notion MCP returned an invalid card page") from None
        if not page.page_id:
            raise BoundaryError("Notion MCP returned an invalid card page")
        return page

    async def find(self, batch_id: str, application_id: str) -> CardPage | None:
        data = await self._call(
            FIND_CARD, {"batch_id": batch_id, "application_id": application_id}
        )
        return self._page(data) if data.get("found") else None

    async def list_batch(self, batch_id: str) -> list[CardPage]:
        data = await self._call(LIST_BATCH_CARDS, {"batch_id": batch_id})
        cards = data.get("cards")
        if not isinstance(cards, list):
            raise BoundaryError("Notion MCP returned an invalid card list")
        return [self._page(c) for c in cards]

    async def create(self, request: CardPublishRequest) -> CardPage:
        properties = mapper.automatic_properties(request, self._clock)
        properties |= mapper.initial_hr_properties()
        return self._page(
            await self._call(
                CREATE_CARD,
                {"properties": properties, "blocks": mapper.automatic_blocks(request)},
            )
        )

    async def update(self, page_id: str, request: CardPublishRequest) -> CardPage:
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

    async def set_selection(self, page_id: str, *, selected: bool) -> None:
        await self._call(
            SET_CARD_SELECTION,
            {
                "page_id": page_id,
                "properties": mapper.selection_properties(selected, self._clock),
            },
        )
