"""Salary MCP end to end over an in-process ASGI transport (no sockets).

Expected values come from domain.salary_band itself, so this test pins the
wiring and the contract, not a second copy of the formula.
"""

from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest

from job_matching import wiring
from job_matching.application.use_cases.policies import load_policy
from job_matching.domain.salary_band import SalaryBandPolicy, salary_band
from job_matching.domain.state import SalaryCheck
from job_matching.infrastructure.mcp.errors import BoundaryError, MCPCallError
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.infrastructure.salary_mcp.client import SalaryMCPClient
from job_matching.shared.config import SalaryMCPSettings, Settings
from job_matching.shared.errors import ConfigurationError, PrivateResourceUnavailable

FIXTURES = Path(__file__).parents[3] / "fixtures" / "policy"
TOKEN = "salary-test-token-" + "x" * 20
URL = "http://127.0.0.1:8101/mcp"


def salary_settings(**overrides):
    values = {"host": "127.0.0.1", "port": 8101, "url": URL, "auth_token": TOKEN}
    return SalaryMCPSettings(**(values | overrides))


@pytest.fixture
def policy():
    provider = FilePolicyProvider(FIXTURES)
    return load_policy(provider, "salary-band", SalaryBandPolicy).value


@asynccontextmanager
async def running(app):
    inner = app.app  # the SDK Starlette app inside the bearer middleware
    async with inner.router.lifespan_context(inner):
        yield httpx2.ASGITransport(app=app)


@pytest.fixture
def app():
    return wiring.build_salary_mcp_app(Settings(policy_dir=FIXTURES), salary_settings())


@pytest.mark.asyncio
async def test_tool_returns_exactly_what_the_domain_function_returns(app, policy):
    first = policy.bands["L1"]
    cases = [(first.min_years, first.low), (first.min_years, first.high + 1)]
    async with running(app) as transport:
        client = SalaryMCPClient(URL, TOKEN, transport=transport)
        for years, pay in cases:
            got = await client.salary_band(years, pay)
            assert isinstance(got, SalaryCheck)
            assert got == salary_band(years, pay, policy)


@pytest.mark.asyncio
@pytest.mark.parametrize(("years", "pay"), [(-1, 100), (1, 0), (1, 10**9)])
async def test_out_of_range_inputs_fail_without_echoing_values(app, years, pay):
    async with running(app) as transport:
        client = SalaryMCPClient(URL, TOKEN, transport=transport)
        # Schema limits fail on the client; the domain's own limit fails on the server.
        with pytest.raises((BoundaryError, MCPCallError)) as caught:
            await client.salary_band(years, pay)
    assert str(pay) not in str(caught.value)


@pytest.mark.asyncio
async def test_wrong_token_is_rejected(app):
    async with running(app) as transport:
        client = SalaryMCPClient(URL, "w" * 32, transport=transport)
        with pytest.raises(MCPCallError):
            await client.salary_band(1, 100)


def test_client_repr_hides_the_token():
    assert TOKEN not in repr(SalaryMCPClient(URL, TOKEN))


def test_server_refuses_to_start_without_policy_or_token():
    with pytest.raises(PrivateResourceUnavailable):
        wiring.build_salary_mcp_app(Settings(policy_dir=None), salary_settings())
    with pytest.raises(ConfigurationError):
        wiring.build_salary_mcp_app(
            Settings(policy_dir=FIXTURES), salary_settings(auth_token="")
        )
