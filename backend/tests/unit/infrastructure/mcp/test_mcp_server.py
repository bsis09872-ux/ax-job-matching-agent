import httpx2
import pytest
from mcp.server.mcpserver import MCPServer

from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.mcp.server import (
    BearerAuthMiddleware,
    http_app,
    transport_security,
)

TOKEN = "s" * 32


def app():
    server = MCPServer("test")

    @server.tool()
    def ping() -> str:
        return "pong"

    return http_app(server, token=TOKEN, host="127.0.0.1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Basic {TOKEN}"}],
)
async def test_requests_without_the_exact_bearer_token_get_401(headers):
    wrapped = app()
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=wrapped), base_url="http://127.0.0.1:1"
    ) as http:
        response = await http.post("/mcp", headers=headers, json={})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in response.text


@pytest.mark.asyncio
async def test_lifespan_passes_through_the_middleware():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    await BearerAuthMiddleware(inner, TOKEN)({"type": "lifespan"}, None, None)
    assert seen == ["lifespan"]


def test_token_is_required_and_strong():
    server = MCPServer("test")
    with pytest.raises(BoundaryError):
        http_app(server, token="short", host="127.0.0.1")


def test_non_loopback_bind_requires_allowed_hosts():
    assert transport_security("127.0.0.1", []) is None
    with pytest.raises(BoundaryError):
        transport_security("0.0.0.0", [])
    settings = transport_security("0.0.0.0", ["salary.internal:443"])
    assert settings.enable_dns_rebinding_protection
    assert settings.allowed_hosts == ["salary.internal:443"]
