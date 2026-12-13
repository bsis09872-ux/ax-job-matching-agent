"""Provider-independent MCP client helpers.

Schemas are validated locally, tools are exposed only from an allowlist, and
results are read as structured JSON without passing provider text to callers.
"""

import json
from collections.abc import Collection
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from mcp import ClientSession, types

from job_matching.infrastructure.mcp.errors import BoundaryError, MCPCallError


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
