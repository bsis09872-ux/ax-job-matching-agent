"""Read-only MCP adapter using an API-verified Drive folder boundary."""

import asyncio
import base64
import binascii
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from google.oauth2.credentials import Credentials
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

from job_matching.infrastructure.drive.google_drive import (
    ENDPOINT,
    FOLDER_MIME,
    MAX_BYTES,
    PDF_MIME,
    SHORTCUT_MIME,
    AuthenticationRequired,
    BoundaryError,
    DriveError,
    file_filter,
    identifier,
    list_children,
    validate_pdf,
    verify_pdf,
)
from job_matching.infrastructure.mcp import client as mcp_client
from job_matching.infrastructure.mcp.client import payload
from job_matching.infrastructure.mcp.errors import MCPCallError

# Shared helpers keep their historical names in this module.
_schema = mcp_client.local_schema
_validate = mcp_client.validate_payload
_decline_elicitation = mcp_client.decline_elicitation

ALLOWED_TOOLS = frozenset(
    {"get_file_metadata", "search_files", "download_file_content"}
)


def mcp_query(folder: str) -> str:
    return f"parentId = '{identifier(folder)}' and {file_filter()}"


def validate_call(
    name: str,
    arguments: Mapping[str, Any],
    tools: Mapping[str, Any],
    allowed_ids: set[str],
    folder: str,
) -> None:
    """Validate every invocation independently of provider tool annotations."""
    identifier(folder)
    if name not in ALLOWED_TOOLS or name not in tools:
        raise BoundaryError("Tool not in discovered read-only allowlist")
    if name == "search_files":
        if arguments.get("query") != mcp_query(folder):
            raise BoundaryError("Search must be constrained to direct folder children")
    else:
        file_id = identifier(arguments.get("fileId"))
        if file_id not in allowed_ids:
            raise BoundaryError("File not in verified direct-child inventory")
        if name == "download_file_content" and file_id == folder:
            raise BoundaryError("Folder downloads are forbidden")
    if (
        name in {"search_files", "get_file_metadata"}
        and arguments.get("excludeContentSnippets") is not True
    ):
        raise BoundaryError("Content snippets must be disabled")
    _validate(dict(arguments), tools[name]["inputSchema"])


async def discover_tools(session: ClientSession) -> dict[str, Any]:
    """Discover paginated schemas but expose only the three allowed read tools."""
    try:
        return await mcp_client.discover_tools(session, ALLOWED_TOOLS)
    except MCPCallError:
        raise DriveError("MCP tool discovery failed") from None


@asynccontextmanager
async def open_mcp_session(
    credentials: Credentials, endpoint: str = ENDPOINT
) -> AsyncIterator[ClientSession]:
    """Open a bounded session; never follow redirects or auto-approve consent."""
    if endpoint != ENDPOINT:
        raise BoundaryError("Unexpected MCP endpoint")
    if not credentials.valid or not credentials.token:
        raise AuthenticationRequired("A current OAuth token is required")
    try:
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {credentials.token}"},
            timeout=httpx2.Timeout(45, read=60),
            follow_redirects=False,
        ) as http:
            async with streamable_http_client(
                endpoint,
                http_client=http,
                terminate_on_close=False,
                max_sse_event_size=32 * 1024 * 1024,
            ) as (read, write):
                async with ClientSession(
                    read,
                    write,
                    read_timeout_seconds=60,
                    elicitation_callback=_decline_elicitation,
                ) as session:
                    await session.initialize()
                    yield session
    except (BoundaryError, AuthenticationRequired, DriveError):
        raise
    except Exception:
        raise DriveError("MCP session failed") from None


class DriveMCP:
    """Small adapter around a caller-owned MCP session and Drive API client.

    Initialize with a folder ID from DriveSettings, then await discover().
    Calls never write to Drive or to the local filesystem.
    """

    def __init__(self, session: ClientSession, drive_service: Any, folder_id: str):
        self.session = session
        self.drive_service = drive_service
        self.folder_id = identifier(folder_id)
        self.tools: dict[str, Any] = {}

    async def discover(self) -> dict[str, Any]:
        self.tools = await discover_tools(self.session)
        return dict(self.tools)

    async def _call(
        self, name: str, arguments: dict[str, Any], allowed_ids: set[str]
    ) -> dict[str, Any]:
        validate_call(name, arguments, self.tools, allowed_ids, self.folder_id)
        try:
            result = await self.session.call_tool(name, arguments)
        except Exception:
            raise DriveError("MCP read operation failed") from None
        if not isinstance(result, types.CallToolResult) or result.is_error:
            raise DriveError("MCP tool returned an error or requires user interaction")
        data = payload(result)
        if "outputSchema" in self.tools[name]:
            _validate(data, self.tools[name]["outputSchema"])
        return data

    async def list_files(self) -> list[dict[str, Any]]:
        """Constrain MCP searches to a freshly API-verified direct-child inventory."""
        inventory = await asyncio.to_thread(
            list_children, self.drive_service, self.folder_id
        )
        allowed = {item["id"] for item in inventory}
        cursor, cursors, seen, items = None, set(), set(), []
        while True:
            args = {
                "query": mcp_query(self.folder_id),
                "excludeContentSnippets": True,
                "pageSize": 100,
            }
            if cursor:
                args["pageToken"] = cursor
            data = await self._call("search_files", args, allowed)
            if data.get("incompleteSearch") or not isinstance(
                data.get("files", []), list
            ):
                raise BoundaryError("Incomplete or invalid MCP listing")
            for item in data.get("files", []):
                if (
                    not isinstance(item, dict)
                    or item.get("id") not in allowed
                    or item.get("parentId") != self.folder_id
                    or item.get("mimeType") in {FOLDER_MIME, SHORTCUT_MIME}
                    or item.get("trashed")
                ):
                    raise BoundaryError("MCP returned an unverified folder child")
                if item["id"] in seen:
                    raise BoundaryError("Duplicate MCP file identity")
                seen.add(item["id"])
                items.append(item)
            cursor = data.get("nextPageToken")
            if not cursor:
                return items
            if not isinstance(cursor, str) or cursor in cursors:
                raise BoundaryError("Invalid or repeated search cursor")
            cursors.add(cursor)

    async def get_metadata(self, file_id: str) -> dict[str, Any]:
        identifier(file_id)
        inventory = await asyncio.to_thread(
            list_children, self.drive_service, self.folder_id
        )
        allowed = {self.folder_id} | {item["id"] for item in inventory}
        data = await self._call(
            "get_file_metadata",
            {"fileId": file_id, "excludeContentSnippets": True},
            allowed,
        )
        if data.get("id") != file_id or data.get("trashed"):
            raise BoundaryError("Unexpected MCP metadata identity")
        if file_id == self.folder_id:
            if data.get("mimeType") != FOLDER_MIME:
                raise BoundaryError("Unexpected folder MIME type")
        elif data.get("parentId") != self.folder_id or data.get("mimeType") in {
            FOLDER_MIME,
            SHORTCUT_MIME,
        }:
            raise BoundaryError("MCP metadata escaped folder boundary")
        return data

    async def download_pdf(self, file_id: str) -> bytes:
        metadata = await asyncio.to_thread(
            verify_pdf, self.drive_service, self.folder_id, file_id
        )
        data = await self._call("download_file_content", {"fileId": file_id}, {file_id})
        if data.get("id") != file_id or data.get("mimeType") != PDF_MIME:
            raise BoundaryError("Unexpected MCP download identity or MIME type")
        encoded = data.get("content")
        if not isinstance(encoded, str) or len(encoded) > (MAX_BYTES * 4 // 3 + 4):
            raise BoundaryError("Missing or oversized Base64 payload")
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise BoundaryError("Invalid Base64 payload") from None
        return validate_pdf(decoded, metadata)
