"""Notion MCP end to end: client -> ASGI -> server -> fake Notion. No sockets."""

import importlib.util
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest

from job_matching.application.ports import NotionStatus
from job_matching.infrastructure.mcp.errors import MCPCallError
from job_matching.infrastructure.mcp.server import http_app
from job_matching.infrastructure.notion.client import NotionMCPClient
from job_matching.infrastructure.notion.server import create_server

_spec = importlib.util.spec_from_file_location(
    "fake_notion", Path(__file__).with_name("fake_notion.py")
)
fake = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake)

MCP_TOKEN = "notion-mcp-test-token-" + "n" * 16
URL = "http://127.0.0.1:8102/mcp"


@asynccontextmanager
async def connected(notion, database_id=fake.DATABASE_ID, *, mcp_token=MCP_TOKEN):
    async def no_wait(_seconds):
        return None

    server = create_server(
        fake.DEV_TOKEN, database_id, transport=notion.transport(), sleep=no_wait
    )
    app = http_app(server, token=MCP_TOKEN, host="127.0.0.1")
    async with app.app.router.lifespan_context(app.app):
        yield NotionMCPClient(URL, mcp_token, transport=httpx2.ASGITransport(app=app))


@pytest.mark.asyncio
async def test_check_connection_reports_integration_and_access():
    notion = fake.FakeNotion()
    async with connected(notion) as client:
        status = await client.check_connection()
    assert status == NotionStatus(integration="fake-dev-bot", target_accessible=True)


@pytest.mark.asyncio
async def test_a_database_the_integration_cannot_open_is_reported_not_raised():
    notion = fake.FakeNotion()
    async with connected(notion, fake.OTHER_DATABASE_ID) as client:
        status = await client.check_connection()
    assert status.target_accessible is False


@pytest.mark.asyncio
async def test_describe_target_returns_property_names_and_types_only():
    notion = fake.FakeNotion()
    async with connected(notion) as client:
        schema = await client.describe_target()
    assert schema == {"이름": "title", "메모": "rich_text"}


@pytest.mark.asyncio
async def test_server_only_reads_from_notion():
    notion = fake.FakeNotion()
    async with connected(notion) as client:
        await client.check_connection()
        await client.describe_target()
    assert notion.requests and {r.method for r in notion.requests} == {"GET"}


@pytest.mark.asyncio
@pytest.mark.parametrize("sources", [0, 2])
async def test_ambiguous_data_sources_are_refused(sources):
    notion = fake.FakeNotion(data_sources=sources)
    async with connected(notion) as client:
        with pytest.raises(MCPCallError):
            await client.describe_target()


@pytest.mark.asyncio
async def test_a_rejected_notion_token_fails_the_call_without_leaking():
    notion = fake.FakeNotion(token="ntn_some_other_token")
    async with connected(notion) as client:
        with pytest.raises(MCPCallError) as caught:
            await client.check_connection()
    assert fake.DEV_TOKEN not in str(caught.value)
    assert fake.SECRET_MESSAGE not in str(caught.value)


@pytest.mark.asyncio
async def test_a_wrong_mcp_token_never_reaches_notion():
    notion = fake.FakeNotion()
    async with connected(notion, mcp_token="w" * 32) as client:
        with pytest.raises(MCPCallError):
            await client.check_connection()
    assert notion.requests == []


def test_client_never_knows_the_notion_token():
    client = NotionMCPClient(URL, MCP_TOKEN)
    assert MCP_TOKEN not in repr(client)
    assert fake.DEV_TOKEN not in repr(vars(client))
