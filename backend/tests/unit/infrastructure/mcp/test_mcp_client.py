from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp import types

from job_matching.infrastructure.mcp.client import (
    call_tool,
    check_endpoint,
    check_token,
    discover_tools,
    is_loopback,
    open_session,
)
from job_matching.infrastructure.mcp.errors import BoundaryError, MCPCallError

TOKEN = "t" * 32


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8101/mcp",
        "http://localhost:8101/mcp",
        "http://[::1]:8101/mcp",
        "https://salary.internal.example/mcp",
    ],
)
def test_endpoint_accepts_loopback_http_and_https(url):
    assert check_endpoint(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://salary.internal.example/mcp",  # plain http off loopback
        "http://10.0.0.5:8101/mcp",
        "ftp://127.0.0.1/mcp",
        "https://user:pass@salary.example/mcp",
        "https://salary.example/mcp?x=1",
        "127.0.0.1:8101/mcp",
        "",
    ],
)
def test_endpoint_rejects_unsafe_urls(url):
    with pytest.raises(BoundaryError):
        check_endpoint(url)


def test_loopback_detection():
    assert is_loopback("127.0.0.2") and is_loopback("LOCALHOST")
    assert not is_loopback("0.0.0.0") and not is_loopback("example.com")


@pytest.mark.parametrize("token", ["", "short", "x" * 31, None])
def test_short_or_missing_tokens_are_rejected_without_echo(token):
    with pytest.raises(BoundaryError) as caught:
        check_token(token)
    if token:
        assert token not in str(caught.value)
    assert check_token(TOKEN) == TOKEN


def tool(name, output_schema=None):
    extra = {"outputSchema": output_schema} if output_schema else {}
    return types.Tool(
        name=name,
        inputSchema={
            "type": "object",
            "properties": {"n": {"type": "integer"}},
            "required": ["n"],
        },
        **extra,
    )


@pytest.mark.asyncio
async def test_discovery_keeps_only_allowlisted_tools():
    session = AsyncMock()
    session.list_tools.return_value = SimpleNamespace(
        tools=[tool("wanted"), tool("other")], next_cursor=None
    )
    assert set(await discover_tools(session, {"wanted"})) == {"wanted"}


@pytest.mark.asyncio
async def test_discovery_failure_is_a_call_error_without_provider_text():
    session = AsyncMock()
    session.list_tools.side_effect = RuntimeError("provider says secret")
    with pytest.raises(MCPCallError) as caught:
        await discover_tools(session, {"wanted"})
    assert "secret" not in str(caught.value)


def discovered(output_schema=None):
    return {
        "wanted": tool("wanted", output_schema).model_dump(
            by_alias=True, exclude_none=True
        )
    }


def result(data, *, error=False):
    return types.CallToolResult(content=[], structured_content=data, is_error=error)


@pytest.mark.asyncio
async def test_call_tool_validates_input_output_and_errors():
    out = {"type": "object", "properties": {"v": {"type": "integer"}}}
    session = AsyncMock()
    session.call_tool.return_value = result({"v": 1})
    assert await call_tool(session, discovered(out), "wanted", {"n": 1}) == {"v": 1}

    with pytest.raises(BoundaryError):  # not discovered
        await call_tool(session, discovered(out), "other", {"n": 1})
    with pytest.raises(BoundaryError):  # input schema
        await call_tool(session, discovered(out), "wanted", {"n": "x"})
    session.call_tool.return_value = result({"v": "x"})
    with pytest.raises(BoundaryError):  # output schema
        await call_tool(session, discovered(out), "wanted", {"n": 1})
    session.call_tool.return_value = result({"v": 1}, error=True)
    with pytest.raises(MCPCallError):
        await call_tool(session, discovered(out), "wanted", {"n": 1})
    session.call_tool.side_effect = RuntimeError("secret")
    with pytest.raises(MCPCallError) as caught:
        await call_tool(session, discovered(out), "wanted", {"n": 1})
    assert "secret" not in str(caught.value)


@pytest.mark.asyncio
async def test_open_session_checks_endpoint_and_token_before_connecting():
    with pytest.raises(BoundaryError):
        async with open_session("http://example.com/mcp", TOKEN):
            pass
    with pytest.raises(BoundaryError):
        async with open_session("http://127.0.0.1:1/mcp", "short"):
            pass
