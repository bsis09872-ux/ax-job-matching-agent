"""Read-only Google Drive MCP adapter (protocol 2026-07-28) with an API-verified folder boundary.

Google's Drive MCP server is stateless: every request carries the client's
capabilities in ``_meta``. Only a ``server/discover`` connection (2026-07-28)
does that; the legacy ``initialize`` handshake cannot, and Google then answers
calls that need approval with -32021 MissingRequiredClientCapability.

Approval (form elicitation) is never given automatically. The caller passes an
``approver``; the default declines. A declined request, an admin block and a
call that needs approval the server cannot ask for are raised as distinct
errors so the caller can decide what to do (see ``source.DriveDocumentSource``).

Measured behaviour (2026-12, see lab/docs/drive-mcp-verification.md):
- files the signed-in account owns need no approval;
- files owned by someone else ask for approval on metadata and text reads,
  but ``download_file_content`` returns -32021 without asking;
- search silently leaves out files that would need approval.
"""

import asyncio
import base64
import binascii
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from mcp import Client, MCPError, types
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

PROTOCOL_VERSION = "2026-07-28"
MISSING_CAPABILITY = -32021
APPROVAL_FIELD = "approval_choice"
DENY_ONCE = "DENY_ONCE"
GOOGLE_ERROR_META = "google.com/error"

ALLOWED_TOOLS = frozenset(
    {"get_file_metadata", "search_files", "download_file_content"}
)

_validate = mcp_client.validate_payload


class ApprovalRequired(DriveError):
    """The server needs a user approval it does not ask for (-32021)."""


class ApprovalDenied(DriveError):
    """The approval request was declined (by the user or the default approver)."""


class AdminPolicyBlocked(DriveError):
    """A Workspace admin policy blocks this agent action."""


class ListingIncomplete(DriveError):
    """MCP search left out files the Drive API lists in the folder."""


# ── approval (form elicitation) ───────────────────────────


@dataclass(frozen=True)
class ApprovalRequest:
    """One Google approval prompt. ``message`` is for the human only; never log it."""

    message: str
    choices: tuple[str, ...]
    labels: tuple[str, ...]


Approver = Callable[[ApprovalRequest], Awaitable[str | None]]


async def deny_all(_request: ApprovalRequest) -> str | None:
    """Default approver: never approve on the user's behalf."""
    return None


@dataclass
class ApprovalHandler:
    """Turns Google's elicitation into an ``ApprovalRequest`` and counts declines."""

    approver: Approver = deny_all
    declines: int = 0

    async def __call__(self, _context: Any, params: Any) -> types.ElicitResult:
        request = approval_request(params)
        choice = await self.approver(request) if request else None
        if request is None or choice not in request.choices or choice == DENY_ONCE:
            self.declines += 1
            return types.ElicitResult(action="decline")
        return types.ElicitResult(action="accept", content={APPROVAL_FIELD: choice})


def approval_request(params: Any) -> ApprovalRequest | None:
    """Read a form elicitation with an ``approval_choice`` enum; anything else is None."""
    if getattr(params, "mode", "form") != "form":
        return None
    schema = getattr(params, "requested_schema", None)
    if hasattr(schema, "model_dump"):
        schema = schema.model_dump(by_alias=True)
    if not isinstance(schema, dict):
        return None
    prop = (schema.get("properties") or {}).get(APPROVAL_FIELD) or {}
    choices = prop.get("enum")
    if not isinstance(choices, list) or not all(isinstance(c, str) for c in choices):
        return None
    labels = prop.get("enumNames")
    if not isinstance(labels, list) or len(labels) != len(choices):
        labels = choices
    message = getattr(params, "message", "")
    return ApprovalRequest(
        message if isinstance(message, str) else "",
        tuple(choices),
        tuple(str(label) for label in labels),
    )


# ── OAuth bearer that refreshes during a session ──────────


class GoogleBearerAuth(httpx2.Auth):
    """Bearer header from Google credentials, refreshed in memory when it expires.

    The token file is not rewritten here; ``google_drive.authenticate`` owns
    persistence at start-up. A 401 triggers one refresh and one resend.
    """

    requires_request_body = True

    def __init__(self, credentials: Credentials) -> None:
        self._credentials = credentials
        self._lock = asyncio.Lock()

    def sync_auth_flow(self, request: httpx2.Request):  # pragma: no cover - async only
        raise RuntimeError("GoogleBearerAuth supports AsyncClient only")

    async def async_auth_flow(self, request: httpx2.Request):
        if not self._credentials.valid:
            await self._refresh()
        request.headers["Authorization"] = f"Bearer {self._credentials.token}"
        response = yield request
        if response.status_code == 401 and self._credentials.refresh_token:
            await self._refresh()
            request.headers["Authorization"] = f"Bearer {self._credentials.token}"
            yield request

    async def _refresh(self) -> None:
        async with self._lock:
            if not self._credentials.refresh_token:
                raise AuthenticationRequired("A current OAuth token is required")
            try:
                await asyncio.to_thread(self._credentials.refresh, Request())
            except RefreshError:
                raise AuthenticationRequired("OAuth refresh was rejected") from None
            except Exception:
                raise DriveError("OAuth refresh failed") from None


# ── session ───────────────────────────────────────────────


@dataclass
class DriveConnection:
    """An open Drive MCP client plus the approval handler it reports declines to."""

    client: Any
    approvals: ApprovalHandler = field(default_factory=ApprovalHandler)
    protocol: str = PROTOCOL_VERSION


def _unwrap(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


def _http_status(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _transport_error(exc: BaseException, default: str) -> Exception:
    status = _http_status(exc)
    if status == 401:
        return AuthenticationRequired("Drive MCP rejected the OAuth token")
    if status == 403:
        return DriveError(
            "Drive MCP refused access (scope, API or OAuth client setting)"
        )
    return DriveError(default)


async def discover_tools(session: Any) -> dict[str, Any]:
    """Discover paginated schemas but expose only the three allowed read tools."""
    try:
        return await mcp_client.discover_tools(session, ALLOWED_TOOLS)
    except MCPCallError:
        raise DriveError("MCP tool discovery failed") from None


@asynccontextmanager
async def open_mcp_session(
    credentials: Credentials,
    endpoint: str = ENDPOINT,
    *,
    approver: Approver = deny_all,
) -> AsyncIterator[DriveConnection]:
    """Open a 2026-07-28 session; never follow redirects or approve by itself.

    Setup failures become fixed-message errors. Errors raised by the caller's
    code inside the ``async with`` body propagate unchanged.
    """
    if endpoint != ENDPOINT:
        raise BoundaryError("Unexpected MCP endpoint")
    if not credentials.token and not credentials.refresh_token:
        raise AuthenticationRequired("A current OAuth token is required")
    approvals = ApprovalHandler(approver)
    entered = closing = False
    try:
        async with httpx2.AsyncClient(
            auth=GoogleBearerAuth(credentials),
            timeout=httpx2.Timeout(45, read=60),
            follow_redirects=False,
        ) as http:
            async with Client(
                streamable_http_client(
                    endpoint,
                    http_client=http,
                    terminate_on_close=False,
                    max_sse_event_size=32 * 1024 * 1024,
                ),
                mode="auto",
                read_timeout_seconds=60,
                elicitation_callback=approvals,
                cache=None,
            ) as client:
                if client.protocol_version != PROTOCOL_VERSION:
                    raise BoundaryError(
                        "Drive MCP did not negotiate protocol 2026-07-28"
                    )
                entered = True
                yield DriveConnection(client, approvals, client.protocol_version)
                closing = True
    except Exception as exc:
        inner = _unwrap(exc)
        if entered and not closing:
            if inner is exc:
                raise
            raise inner from None
        if isinstance(inner, (BoundaryError, AuthenticationRequired, DriveError)):
            raise inner from None
        raise _transport_error(
            inner, "MCP session close failed" if closing else "MCP session failed"
        ) from None


# ── tool calls inside the verified folder ─────────────────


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


def google_reason(result: types.CallToolResult) -> str | None:
    """ErrorInfo.reason from ``_meta["google.com/error"]``, if Google sent it."""
    error = (result.meta or {}).get(GOOGLE_ERROR_META)
    if not isinstance(error, dict):
        return None
    for detail in error.get("details") or []:
        if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
            return detail["reason"]
    reason = error.get("reason")
    return reason if isinstance(reason, str) else None


class DriveMCP:
    """Small adapter around an open ``DriveConnection`` and a Drive API client.

    Initialize with a folder ID from DriveSettings, then await discover().
    Calls never write to Drive or to the local filesystem.
    """

    def __init__(self, connection: DriveConnection, drive_service: Any, folder_id: str):
        self.connection = connection
        self.drive_service = drive_service
        self.folder_id = identifier(folder_id)
        self.tools: dict[str, Any] = {}

    async def discover(self) -> dict[str, Any]:
        self.tools = await discover_tools(self.connection.client.session)
        return dict(self.tools)

    async def _call(
        self, name: str, arguments: dict[str, Any], allowed_ids: set[str]
    ) -> dict[str, Any]:
        validate_call(name, arguments, self.tools, allowed_ids, self.folder_id)
        declines = self.connection.approvals.declines
        try:
            result = await self.connection.client.call_tool(name, arguments)
        except MCPError as exc:
            if exc.error.code == MISSING_CAPABILITY:
                raise ApprovalRequired(
                    "Drive MCP needs a user approval it cannot request for this call"
                ) from None
            raise DriveError("MCP read operation failed") from None
        except (BoundaryError, AuthenticationRequired, DriveError):
            raise
        except Exception as exc:
            raise _transport_error(_unwrap(exc), "MCP read operation failed") from None
        if not isinstance(result, types.CallToolResult):
            raise DriveError("Unexpected MCP result shape")
        if result.is_error:
            reason = google_reason(result)
            if reason == "AdminPolicyBlock":
                raise AdminPolicyBlocked("An admin policy blocks this Drive action")
            if reason == "UserDeniedAction" or (
                reason is None and self.connection.approvals.declines > declines
            ):
                raise ApprovalDenied("The Drive approval request was declined")
            raise DriveError("MCP tool returned an error")
        data = payload(result)
        if "outputSchema" in self.tools[name]:
            _validate(data, self.tools[name]["outputSchema"])
        return data

    async def list_files(self) -> list[dict[str, Any]]:
        """List the folder through MCP search, checked against a fresh Drive API inventory.

        Duplicates across pages are dropped (Google documents them). Files the
        API lists but MCP search leaves out raise ``ListingIncomplete``.
        """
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
                    continue
                seen.add(item["id"])
                items.append(item)
            cursor = data.get("nextPageToken")
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in cursors:
                raise BoundaryError("Invalid or repeated search cursor")
            cursors.add(cursor)
        if seen != allowed:
            raise ListingIncomplete(
                f"MCP search returned {len(seen)} of {len(allowed)} folder files"
            )
        return items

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
