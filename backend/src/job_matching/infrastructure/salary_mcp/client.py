"""Client adapter for the salary reference MCP server (implements SalaryReference)."""

import httpx2
from pydantic import ValidationError

from job_matching.domain.state import SalaryCheck
from job_matching.infrastructure.mcp.client import (
    call_tool,
    check_endpoint,
    check_token,
    discover_tools,
    open_session,
)
from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.salary_mcp.server import TOOL

ALLOWED_TOOLS = frozenset({TOOL})


class SalaryMCPClient:
    """One short session per call; the token is sent only as a bearer header."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = check_endpoint(url)
        self._token = check_token(token)
        self._transport = transport

    def __repr__(self) -> str:
        return f"SalaryMCPClient(url={self._url!r})"

    async def salary_band(self, years: float, base_pay: int) -> SalaryCheck:
        async with open_session(
            self._url, self._token, transport=self._transport
        ) as session:
            tools = await discover_tools(session, ALLOWED_TOOLS)
            data = await call_tool(
                session, tools, TOOL, {"years": years, "base_pay": base_pay}
            )
        try:
            return SalaryCheck.model_validate(data)
        except ValidationError:
            raise BoundaryError("Salary MCP returned an invalid SalaryCheck") from None
