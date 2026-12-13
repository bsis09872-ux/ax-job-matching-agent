import importlib.util
from pathlib import Path

import httpx2
import pytest

from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.infrastructure.notion.rest import (
    NOTION_VERSION,
    NotionAPIError,
    NotionRestClient,
    notion_id,
)

_spec = importlib.util.spec_from_file_location(
    "fake_notion", Path(__file__).with_name("fake_notion.py")
)
fake = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake)


def client(notion, **kw):
    return NotionRestClient(fake.DEV_TOKEN, transport=notion.transport(), **kw)


@pytest.mark.asyncio
async def test_requests_are_authenticated_versioned_and_read_only():
    notion = fake.FakeNotion()
    async with client(notion) as rest:
        assert (await rest.me())["name"] == "fake-dev-bot"
        database = await rest.retrieve_database(fake.DATABASE_ID)
        await rest.retrieve_data_source(database["data_sources"][0]["id"])
    assert {r.method for r in notion.requests} == {"GET"}
    for request in notion.requests:
        assert request.url.host == "api.notion.com"
        assert request.url.path.startswith("/v1/")
        assert request.headers["notion-version"] == NOTION_VERSION
        assert request.headers["authorization"] == f"Bearer {fake.DEV_TOKEN}"


def test_client_exposes_no_write_methods_and_hides_the_token():
    rest = NotionRestClient(fake.DEV_TOKEN)
    public = {name for name in dir(rest) if not name.startswith("_")}
    assert public == {"me", "retrieve_database", "retrieve_data_source", "close"}
    assert fake.DEV_TOKEN not in repr(rest)


@pytest.mark.parametrize(
    "value",
    ["", "../users/me", "11111111-2222-3333-4444-55555555555", "x" * 32, None],
)
def test_only_notion_ids_reach_url_paths(value):
    with pytest.raises(BoundaryError):
        notion_id(value)
    assert notion_id(fake.DATABASE_ID.upper()) == fake.DATABASE_ID
    assert notion_id(fake.DATABASE_ID.replace("-", "")) == fake.DATABASE_ID.replace(
        "-", ""
    )


@pytest.mark.asyncio
async def test_errors_keep_status_and_code_but_drop_messages_and_tokens():
    notion = fake.FakeNotion()
    async with client(notion) as rest:
        with pytest.raises(NotionAPIError) as caught:
            await rest.retrieve_database(fake.OTHER_DATABASE_ID)
    assert (caught.value.status, caught.value.code) == (404, "object_not_found")
    text = str(caught.value)
    assert fake.SECRET_MESSAGE not in text and fake.DEV_TOKEN not in text

    wrong = NotionRestClient("ntn_other_token", transport=notion.transport())
    async with wrong as rest:
        with pytest.raises(NotionAPIError) as caught:
            await rest.me()
    assert caught.value.code == "unauthorized"


@pytest.mark.asyncio
async def test_rate_limits_are_retried_with_a_capped_retry_after():
    notion = fake.FakeNotion()
    notion.overrides["/v1/users/me"] = [
        httpx2.Response(429, headers={"retry-after": "120"}, json={"code": "x"}),
        httpx2.Response(503, json={"code": "service_unavailable"}),
    ]
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    async with client(notion, sleep=sleep) as rest:
        assert (await rest.me())["type"] == "bot"
    assert waits == [10.0, 2.0]


@pytest.mark.asyncio
async def test_retries_stop_at_the_limit():
    notion = fake.FakeNotion()
    notion.overrides["/v1/users/me"] = [
        httpx2.Response(429, json={"code": "rate_limited"}) for _ in range(3)
    ]

    async def sleep(_seconds):
        return None

    async with client(notion, sleep=sleep, max_retries=2) as rest:
        with pytest.raises(NotionAPIError) as caught:
            await rest.me()
    assert caught.value.code == "rate_limited"


@pytest.mark.asyncio
async def test_transport_failures_and_bad_json_are_reported_by_code():
    def broken(_request):
        raise httpx2.ConnectError("secret host detail")

    async with NotionRestClient(
        fake.DEV_TOKEN, transport=httpx2.MockTransport(broken)
    ) as rest:
        with pytest.raises(NotionAPIError) as caught:
            await rest.me()
    assert caught.value.code == "transport_error"
    assert "secret" not in str(caught.value)

    def not_json(_request):
        return httpx2.Response(200, text="<html>")

    async with NotionRestClient(
        fake.DEV_TOKEN, transport=httpx2.MockTransport(not_json)
    ) as rest:
        with pytest.raises(NotionAPIError, match="invalid_json"):
            await rest.me()


def test_an_empty_token_is_rejected():
    with pytest.raises(BoundaryError):
        NotionRestClient("  ")
