"""Salary reference MCP server.

Wraps domain.salary_band as one read-only tool. The band table comes from the
validated private policy passed in at start-up; this module holds no formula
and no policy values of its own. Errors never echo inputs or policy values.
"""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from job_matching.domain.salary_band import SalaryBandPolicy, salary_band
from job_matching.domain.state import SalaryCheck

SERVER_NAME = "job-matching-salary"
TOOL = "salary_band"


def create_server(policy: SalaryBandPolicy) -> MCPServer:
    server = MCPServer(
        SERVER_NAME,
        instructions=(
            "Reference salary band for interview context. Never use it for "
            "scores, ranking or selection."
        ),
        log_level="WARNING",
    )

    @server.tool(
        name=TOOL,
        description=(
            "Compare a desired annual base pay (10k KRW units) with the assumed "
            "band for the candidate's full years of experience."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True, idempotentHint=True, openWorldHint=False
        ),
    )
    def salary_band_tool(
        years: Annotated[float, Field(ge=0, allow_inf_nan=False)],
        base_pay: Annotated[int, Field(gt=0)],
    ) -> SalaryCheck:
        try:
            return salary_band(years, base_pay, policy)
        except ValueError:
            raise ToolError("Input is outside the accepted range") from None

    return server
