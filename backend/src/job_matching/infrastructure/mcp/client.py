"""Provider-independent MCP client helpers.

Schemas are validated locally, tools are exposed only from an allowlist, and
results are read as structured JSON without passing provider text to callers.
"""

import ipaddress
import json
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx2
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

from job_matching.infrastructure.mcp.errors import BoundaryError, MCPCallError

MIN_TOKEN_LENGTH = 32
LOOPBACK_NAMES = frozenset({"localhost"})


def is_loopback(host: str) -> bool:
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_endpoint(url: str) -> str:
    """Accept http only on loopback; anything else must be https with a path."""
    parts = urlsplit(url)
    if not parts.hostname or not parts.path or parts.query or parts.fragment:
        raise BoundaryError("MCP endpoint must be an absolute URL with a path")
    if parts.username or parts.password:
        raise BoundaryError("MCP endpoint must not embed credentials")
    if parts.scheme == "https" or (
        parts.scheme == "http" and is_loopback(parts.hostname)
    ):
        return url
    raise BoundaryError("Non-loopback MCP endpoints must use https")


def check_token(token: str) -> str:
    if not isinstance(token, str) or len(token) < MIN_TOKEN_LENGTH:
        raise BoundaryError(
            f"MCP bearer token must be at least {MIN_TOKEN_LENGTH} characters"
        )
    return token


def local_schema(schema: Any) -> Draft202012Validator:
    """Validate schemas locally; remote reference resolution is forbidden."""

    def check_refs(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"$ref", "$dynamicRef"} and (
                    not isinstance(value, str) or not value.startswith("#")
                ):
                    raise BoundaryError("Remote schema references are forbidden")
                check_refs(value)
        elif isinstance(node, list):
            for value in node:
                check_refs(value)

    check_refs(schema)
    try:
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema)
    except (SchemaError, TypeError):
        raise BoundaryError("Invalid tool schema") from None


def validate_payload(value: Any, schema: Any) -> None:
    validator = local_schema(schema)
    try:
        validator.validate(value)
    except ValidationError:
        raise BoundaryError("Tool payload does not match its schema") from None
    except Exception:
        raise BoundaryError("Tool schema could not be resolved locally") from None


async def discover_tools(
    session: ClientSession, allowed: Collection[str]
) -> dict[str, Any]:
    """Discover paginated schemas but keep only the allowlisted tools."""
    tools, cursor, cursors = {}, None, set()
    while True:
        try:
            response = await session.list_tools(
                params=types.PaginatedRequestParams(cursor=cursor)
            )
        except Exception:
            raise MCPCallError("MCP tool discovery failed") from None
        for tool in response.tools:
            if tool.name not in allowed:
                continue
            if tool.name in tools:
                raise BoundaryError("Duplicate MCP tool definition")
            definition = tool.model_dump(by_alias=True, exclude_none=True)
            local_schema(definition["inputSchema"])
            if "outputSchema" in definition:
                local_schema(definition["outputSchema"])
            tools[tool.name] = definition
        cursor = response.next_cursor
        if not cursor:
            return tools
        if not isinstance(cursor, str) or cursor in cursors:
            raise BoundaryError("Invalid or repeated tool cursor")
        cursors.add(cursor)


def payload(result: types.CallToolResult) -> dict[str, Any]:
    """Read structured JSON without exposing text/error messages to callers."""
    data = result.structured_content
    if data is None:
        for block in result.content:
            if block.type == "text":
                try:
                    data = json.loads(block.text)
                    break
                except (ValueError, TypeError):
                    continue
    if not isinstance(data, dict):
        raise BoundaryError("No structured JSON object in tool result")
    return data


async def decline_elicitation(_context: Any, _params: Any) -> types.ElicitResult:
    """Never approve server-initiated user interaction on the user's behalf."""
    return types.ElicitResult(action="decline")


@asynccontextmanager
async def open_session(
    url: str,
    token: str,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> AsyncIterator[ClientSession]:
    """Open a bearer-authenticated Streamable HTTP session to one of our servers.

    ``transport`` exists for offline tests (an ASGI transport); production uses
    the default network transport. Redirects are never followed.
    """
    check_endpoint(url)
    check_token(token)
    try:
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx2.Timeout(30, read=60),
            follow_redirects=False,
            transport=transport,
        ) as http:
            async with streamable_http_client(url, http_client=http) as (read, write):
                async with ClientSession(
                    read,
                    write,
                    read_timeout_seconds=60,
                    elicitation_callback=decline_elicitation,
                ) as session:
                    await session.initialize()
                    yield session
    except (BoundaryError, MCPCallError):
        raise
    except Exception:
        raise MCPCallError("MCP session failed") from None


async def call_tool(
    session: ClientSession,
    tools: Mapping[str, Any],
    name: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Call one discovered tool with schema checks on both sides of the call."""
    if name not in tools:
        raise BoundaryError("Tool not in discovered allowlist")
    validate_payload(dict(arguments), tools[name]["inputSchema"])
    try:
        result = await session.call_tool(name, dict(arguments))
    except Exception:
        raise MCPCallError("MCP tool call failed") from None
    if not isinstance(result, types.CallToolResult) or result.is_error:
        raise MCPCallError("MCP tool returned an error")
    data = payload(result)
    if "outputSchema" in tools[name]:
        validate_payload(data, tools[name]["outputSchema"])
    return data
