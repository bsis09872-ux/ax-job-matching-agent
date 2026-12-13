"""Shared Streamable HTTP hosting for this project's own MCP servers.

Every request needs a bearer token, locally as well as in the cloud. Binding is
loopback-first; a non-loopback bind must name the Host values it accepts so
DNS rebinding protection stays on. Request bodies and tool results are never
logged here.
"""

import hmac
from collections.abc import Sequence

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from job_matching.infrastructure.mcp.client import check_token, is_loopback
from job_matching.infrastructure.mcp.errors import BoundaryError

MCP_PATH = "/mcp"


class BearerAuthMiddleware:
    """Reject HTTP requests without the exact bearer token; pass lifespan through."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self._expected = f"Bearer {check_token(token)}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            supplied = dict(scope.get("headers", [])).get(b"authorization", b"")
            if not hmac.compare_digest(supplied, self._expected):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"www-authenticate", b"Bearer"),
                        ],
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": b'{"error":"unauthorized"}',
                    }
                )
                return
        await self.app(scope, receive, send)


def transport_security(
    host: str, allowed_hosts: Sequence[str]
) -> TransportSecuritySettings | None:
    """Loopback binds use the SDK's loopback defaults; others must list hosts."""
    if is_loopback(host):
        return None
    if not allowed_hosts:
        raise BoundaryError("A non-loopback MCP bind must list its allowed hosts")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(allowed_hosts),
        allowed_origins=[],
    )


def http_app(
    server: MCPServer,
    *,
    token: str,
    host: str,
    allowed_hosts: Sequence[str] = (),
) -> BearerAuthMiddleware:
    """Wrap a server's Streamable HTTP app in bearer authentication."""
    inner = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        transport_security=transport_security(host, allowed_hosts),
        host=host,
    )
    return BearerAuthMiddleware(inner, token)


def serve(app: ASGIApp, *, host: str, port: int) -> None:  # pragma: no cover
    """Run an app with uvicorn. Access logs are off so no request line is kept."""
    import uvicorn

    uvicorn.run(app, host=host, port=port, access_log=False, log_level="warning")
