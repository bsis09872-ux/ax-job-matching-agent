"""Notion REST client on the data source API.

NotionRestClient only reads. NotionWriteClient adds the writes the card writer
and the schema apply step need; the MCP server builds one only when card
writes are enabled, which wiring does not do before the card schema is approved.
Retries: 429 is retried for every method (Notion did not process it);
502/503/504 only for GET and DELETE, so a create or append is never repeated
blindly — the publishing service recovers those by card key.
Errors carry the HTTP status and Notion's error code, never the response
message (it may quote identifiers) and never the token.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2

from job_matching.infrastructure.mcp.errors import BoundaryError

API = "https://api.notion.com/v1"
# Verified against the DEV and PROD integrations on 2026-12-13.
NOTION_VERSION = "2025-09-03"
RETRY_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRY_AFTER = 10.0

_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class NotionAPIError(Exception):
    def __init__(self, status: int | None, code: str) -> None:
        super().__init__(f"Notion API error (status={status}, code={code})")
        self.status = status
        self.code = code


def notion_id(value: str) -> str:
    """Accept a Notion object ID only, so nothing else can reach a URL path."""
    if not isinstance(value, str) or not _ID.fullmatch(value.lower()):
        raise BoundaryError("Invalid Notion object ID")
    return value.lower()


class NotionRestClient:
    def __init__(
        self,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        max_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not isinstance(token, str) or not token.strip():
            raise BoundaryError("A Notion integration token is required")
        self._http = httpx2.AsyncClient(
            base_url=API,
            headers={
                "Authorization": f"Bearer {token}",
                "Notion-Version": NOTION_VERSION,
            },
            timeout=httpx2.Timeout(20),
            follow_redirects=False,
            transport=transport,
        )
        self._max_retries = max_retries
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"NotionRestClient(version={NOTION_VERSION!r})"

    async def __aenter__(self) -> "NotionRestClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str) -> dict[str, Any]:
        return await self._send("GET", path)

    async def _send(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        retry = RETRY_STATUSES if method in ("GET", "DELETE") else {429}
        for attempt in range(self._max_retries + 1):
            try:
                response = await self._http.request(method, path, json=json)
            except httpx2.HTTPError:
                raise NotionAPIError(None, "transport_error") from None
            if response.status_code in retry and attempt < self._max_retries:
                await self._sleep(self._retry_after(response, attempt))
                continue
            if response.status_code != 200:
                raise NotionAPIError(response.status_code, self._code(response))
            try:
                data = response.json()
            except ValueError:
                raise NotionAPIError(response.status_code, "invalid_json") from None
            if not isinstance(data, dict):
                raise NotionAPIError(response.status_code, "invalid_json")
            return data
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _retry_after(response: httpx2.Response, attempt: int) -> float:
        try:
            seconds = float(response.headers.get("retry-after", ""))
        except ValueError:
            seconds = 2.0**attempt
        return min(max(seconds, 0.0), MAX_RETRY_AFTER)

    @staticmethod
    def _code(response: httpx2.Response) -> str:
        try:
            code = response.json().get("code")
        except (ValueError, AttributeError):
            code = None
        return code if isinstance(code, str) and code.isidentifier() else "unknown"

    async def me(self) -> dict[str, Any]:
        return await self._get("/users/me")

    async def retrieve_database(self, database_id: str) -> dict[str, Any]:
        return await self._get(f"/databases/{notion_id(database_id)}")

    async def retrieve_data_source(self, data_source_id: str) -> dict[str, Any]:
        return await self._get(f"/data_sources/{notion_id(data_source_id)}")


class NotionWriteClient(NotionRestClient):
    """Adds the writes the card writer and schema apply step need.

    Kept apart so the read-only client stays read-only; only the MCP server
    with card writes enabled builds one.
    """

    def __repr__(self) -> str:
        return f"NotionWriteClient(version={NOTION_VERSION!r})"

    async def query_data_source(
        self, data_source_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._send(
            "POST", f"/data_sources/{notion_id(data_source_id)}/query", body
        )

    async def update_data_source(
        self, data_source_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._send(
            "PATCH", f"/data_sources/{notion_id(data_source_id)}", body
        )

    async def create_page(self, body: dict[str, Any]) -> dict[str, Any]:
        return await self._send("POST", "/pages", body)

    async def update_page(self, page_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._send("PATCH", f"/pages/{notion_id(page_id)}", body)

    async def list_children(
        self, block_id: str, cursor: str | None = None
    ) -> dict[str, Any]:
        query = "?page_size=100" + (
            f"&start_cursor={notion_id(cursor)}" if cursor else ""
        )
        return await self._send("GET", f"/blocks/{notion_id(block_id)}/children{query}")

    async def append_children(
        self, block_id: str, children: list[dict[str, Any]], after: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"children": children}
        if after:
            body["after"] = notion_id(after)
        return await self._send(
            "PATCH", f"/blocks/{notion_id(block_id)}/children", body
        )

    async def delete_block(self, block_id: str) -> dict[str, Any]:
        return await self._send("DELETE", f"/blocks/{notion_id(block_id)}")
