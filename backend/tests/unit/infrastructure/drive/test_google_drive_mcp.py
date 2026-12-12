"""MCP session and boundary checks with fully synthetic in-process responses."""

import base64
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from mcp import types

from job_matching.infrastructure.drive.google_drive import (
    ENDPOINT,
    MAX_BYTES,
    PDF_MIME,
    AuthenticationRequired,
    BoundaryError,
    DriveError,
)
from job_matching.infrastructure.drive.google_drive_mcp import (
    ALLOWED_TOOLS,
    DriveMCP,
    discover_tools,
    open_mcp_session,
    payload,
)


def result(data, *, error=False, structured=True):
    return types.CallToolResult(
        content=[]
        if structured
        else [types.TextContent(type="text", text=json.dumps(data))],
        structured_content=data if structured else None,
        is_error=error,
    )


def tool(name, *, input_schema=None, output_schema=None):
    return types.Tool(
        name=name,
        inputSchema=input_schema or {"type": "object"},
        **({"outputSchema": output_schema} if output_schema is not None else {}),
    )


@pytest.fixture
def adapter():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "pdf", "mimeType": PDF_MIME, "parents": ["folder"]}]
    }
    service.files.return_value.get.return_value.execute.return_value = {
        "id": "pdf",
        "mimeType": PDF_MIME,
        "parents": ["folder"],
        "size": "9",
    }
    session = SimpleNamespace(call_tool=AsyncMock(), list_tools=AsyncMock())
    client = DriveMCP(session, service, "folder")
    client.tools = {name: {"inputSchema": {"type": "object"}} for name in ALLOWED_TOOLS}
    return client, session, service


@pytest.mark.asyncio
async def test_discovery_paginates_and_excludes_write_tools():
    session = SimpleNamespace(
        list_tools=AsyncMock(
            side_effect=[
                types.ListToolsResult(
                    tools=[tool("trash_file"), tool("search_files")],
                    nextCursor="second",
                ),
                types.ListToolsResult(tools=[tool("get_file_metadata")]),
            ]
        )
    )
    found = await discover_tools(session)
    assert set(found) == {"search_files", "get_file_metadata"}
    assert session.list_tools.call_args_list[1].kwargs["params"].cursor == "second"


@pytest.mark.asyncio
async def test_discovery_rejects_repeated_cursor():
    session = SimpleNamespace(
        list_tools=AsyncMock(
            return_value=types.ListToolsResult(tools=[], nextCursor="same")
        )
    )
    with pytest.raises(BoundaryError):
        await discover_tools(session)
    assert session.list_tools.await_count == 2


@pytest.mark.asyncio
async def test_discovery_rejects_duplicate_and_remote_schema():
    for tools in [
        [tool("search_files"), tool("search_files")],
        [tool("search_files", input_schema={"$ref": "https://invalid.example/schema"})],
    ]:
        session = SimpleNamespace(
            list_tools=AsyncMock(return_value=types.ListToolsResult(tools=tools))
        )
        with pytest.raises(BoundaryError):
            await discover_tools(session)


@pytest.mark.asyncio
async def test_mcp_search_refreshes_api_and_checks_every_page(adapter):
    client, session, service = adapter
    session.call_tool.side_effect = [
        result({"files": [], "nextPageToken": "second"}),
        result({"files": [{"id": "pdf", "parentId": "folder", "mimeType": PDF_MIME}]}),
    ]
    files = await client.list_files()
    assert files[0]["id"] == "pdf"
    service.files.return_value.list.assert_called_once()
    calls = session.call_tool.call_args_list
    assert calls[1].args[1]["pageToken"] == "second"
    assert all(c.args[1]["excludeContentSnippets"] is True for c in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "file",
    [
        {"id": "outside", "parentId": "folder"},
        {"id": "pdf", "parentId": "elsewhere"},
        {
            "id": "pdf",
            "parentId": "folder",
            "mimeType": "application/vnd.google-apps.shortcut",
        },
        {"id": "pdf", "parentId": "folder", "trashed": True},
    ],
)
async def test_mcp_search_rejects_unverified_items(adapter, file):
    client, session, _ = adapter
    session.call_tool.return_value = result({"files": [file]})
    with pytest.raises(BoundaryError):
        await client.list_files()


@pytest.mark.asyncio
async def test_mcp_search_rejects_repeated_cursor(adapter):
    client, session, _ = adapter
    session.call_tool.return_value = result({"files": [], "nextPageToken": "same"})
    with pytest.raises(BoundaryError):
        await client.list_files()
    assert session.call_tool.await_count == 2


@pytest.mark.asyncio
async def test_mcp_missing_tool_never_calls_server(adapter):
    client, session, _ = adapter
    client.tools = {}
    with pytest.raises(BoundaryError):
        await client.list_files()
    session.call_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_mcp_input_and_output_schema_validation(adapter):
    client, session, _ = adapter
    client.tools["get_file_metadata"]["inputSchema"] = {
        "type": "object",
        "required": ["not-provided"],
    }
    with pytest.raises(BoundaryError):
        await client.get_metadata("pdf")
    session.call_tool.assert_not_awaited()
    client.tools["get_file_metadata"] = {
        "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object", "required": ["required-output"]},
    }
    session.call_tool.return_value = result({"id": "pdf", "parentId": "folder"})
    with pytest.raises(BoundaryError):
        await client.get_metadata("pdf")


@pytest.mark.asyncio
async def test_mcp_outside_metadata_rejected_before_request(adapter):
    client, session, _ = adapter
    with pytest.raises(BoundaryError):
        await client.get_metadata("outside")
    session.call_tool.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [{"id": "other", "parentId": "folder"}, {"id": "pdf", "parentId": "outside"}],
)
async def test_mcp_metadata_identity_and_parent_validated(adapter, data):
    client, session, _ = adapter
    session.call_tool.return_value = result(data)
    with pytest.raises(BoundaryError):
        await client.get_metadata("pdf")


@pytest.mark.asyncio
async def test_mcp_metadata_success_and_redacted_failure(adapter):
    client, session, _ = adapter
    data = {"id": "pdf", "parentId": "folder", "mimeType": PDF_MIME}
    session.call_tool.return_value = result(data)
    assert await client.get_metadata("pdf") == data
    session.call_tool.return_value = result(
        {"message": "sensitive-provider-body"}, error=True
    )
    with pytest.raises(DriveError) as caught:
        await client.get_metadata("pdf")
    assert "sensitive" not in str(caught.value)
    session.call_tool.side_effect = RuntimeError("sensitive-provider-body")
    with pytest.raises(DriveError) as caught:
        await client.get_metadata("pdf")
    assert "sensitive" not in str(caught.value)


@pytest.mark.asyncio
async def test_mcp_download_returns_memory_bytes(adapter, tmp_path, monkeypatch):
    client, session, service = adapter
    monkeypatch.chdir(tmp_path)
    data = b"%PDF-test"
    session.call_tool.return_value = result(
        {"id": "pdf", "mimeType": PDF_MIME, "content": base64.b64encode(data).decode()}
    )
    assert await client.download_pdf("pdf") == data
    service.files.return_value.get.assert_called_once()
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_mcp_download_rechecks_membership_before_call(adapter):
    client, session, service = adapter
    service.files.return_value.list.return_value.execute.return_value = {"files": []}
    with pytest.raises(BoundaryError):
        await client.download_pdf("pdf")
    session.call_tool.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "override",
    [
        {"id": "other"},
        {"mimeType": "text/plain"},
        {"content": "%%%"},
        {"content": base64.b64encode(b"not-a-pdf").decode()},
        {"content": base64.b64encode(b"%PDF-longer-than-metadata").decode()},
        {"content": None},
    ],
)
async def test_mcp_download_rejects_invalid_identity_or_bytes(adapter, override):
    client, session, _ = adapter
    session.call_tool.return_value = result(
        {
            "id": "pdf",
            "mimeType": PDF_MIME,
            "content": base64.b64encode(b"%PDF-test").decode(),
            **override,
        }
    )
    with pytest.raises(BoundaryError):
        await client.download_pdf("pdf")


@pytest.mark.asyncio
async def test_mcp_download_rejects_encoded_size_before_decode(adapter):
    client, session, _ = adapter
    session.call_tool.return_value = result(
        {"id": "pdf", "mimeType": PDF_MIME, "content": "A" * (MAX_BYTES * 4 // 3 + 5)}
    )
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive_mcp.base64.b64decode"
        ) as decode,
        pytest.raises(BoundaryError),
    ):
        await client.download_pdf("pdf")
    decode.assert_not_called()


def test_payload_accepts_json_text_but_rejects_non_object():
    assert payload(result({"id": "pdf"}, structured=False)) == {"id": "pdf"}
    with pytest.raises(BoundaryError):
        payload(
            types.CallToolResult(content=[types.TextContent(type="text", text="[]")])
        )


@pytest.mark.asyncio
async def test_open_session_uses_public_transport_and_declines_approval():
    credentials = SimpleNamespace(valid=True, token="synthetic-test-token")
    http, session = AsyncMock(), AsyncMock()
    session.__aenter__.return_value = session
    http.__aenter__.return_value = http

    @asynccontextmanager
    async def transport(*_args, **kwargs):
        assert kwargs["http_client"] is http
        assert kwargs["terminate_on_close"] is False
        yield "read", "write"

    with (
        patch(
            "job_matching.infrastructure.drive.google_drive_mcp.httpx2.AsyncClient",
            return_value=http,
        ) as client_factory,
        patch(
            "job_matching.infrastructure.drive.google_drive_mcp.streamable_http_client",
            side_effect=transport,
        ),
        patch(
            "job_matching.infrastructure.drive.google_drive_mcp.ClientSession",
            return_value=session,
        ) as factory,
    ):
        async with open_mcp_session(credentials) as connected:
            assert connected is session
        assert client_factory.call_args.kwargs["follow_redirects"] is False
        assert (
            client_factory.call_args.kwargs["headers"]["Authorization"]
            == "Bearer synthetic-test-token"
        )
        callback = factory.call_args.kwargs["elicitation_callback"]
        assert (await callback(None, None)).action == "decline"
        session.initialize.assert_awaited_once()
        session.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_open_session_rejects_bad_endpoint_and_expired_credentials():
    for credentials, endpoint, error in [
        (
            SimpleNamespace(valid=True, token="test"),
            "https://invalid.example/mcp",
            BoundaryError,
        ),
        (SimpleNamespace(valid=False, token="test"), ENDPOINT, AuthenticationRequired),
    ]:
        with pytest.raises(error):
            async with open_mcp_session(credentials, endpoint):
                pytest.fail("Connection must be rejected")
