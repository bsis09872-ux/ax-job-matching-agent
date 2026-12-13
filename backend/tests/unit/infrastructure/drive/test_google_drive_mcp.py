"""MCP session and boundary checks with fully synthetic in-process responses."""

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx2
import pytest
from google.auth.exceptions import RefreshError
from mcp import MCPError, types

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
    PROTOCOL_VERSION,
    AdminPolicyBlocked,
    ApprovalDenied,
    ApprovalHandler,
    ApprovalRequired,
    DriveConnection,
    DriveMCP,
    GoogleBearerAuth,
    ListingIncomplete,
    approval_request,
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
    session = SimpleNamespace(
        call_tool=AsyncMock(), session=SimpleNamespace(list_tools=AsyncMock())
    )
    client = DriveMCP(DriveConnection(session), service, "folder")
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


# ── approval (form elicitation) ───────────────────────────


def elicitation(choices=("ALLOW_ONCE", "DENY_ONCE"), *, mode="form", names=None):
    prop = {"type": "string", "enum": list(choices)}
    if names is not None:
        prop["enumNames"] = names
    return SimpleNamespace(
        mode=mode,
        message="synthetic approval text",
        requested_schema={"type": "object", "properties": {"approval_choice": prop}},
    )


def test_approval_request_reads_choices_and_labels():
    request = approval_request(elicitation(names=["Allow once", "Deny"]))
    assert request.choices == ("ALLOW_ONCE", "DENY_ONCE")
    assert request.labels == ("Allow once", "Deny")
    assert approval_request(elicitation(names=["only one"])).labels == request.choices
    assert approval_request(elicitation(mode="url")) is None
    no_enum = SimpleNamespace(
        mode="form", message="", requested_schema={"type": "object"}
    )
    assert approval_request(no_enum) is None


@pytest.mark.asyncio
async def test_default_handler_declines_and_counts():
    handler = ApprovalHandler()
    result = await handler(None, elicitation())
    assert result.action == "decline" and result.content is None
    assert handler.declines == 1


@pytest.mark.asyncio
async def test_handler_accepts_only_an_offered_non_deny_choice():
    async def approver(request):
        return answers.pop(0)

    answers = ["ALLOW_ONCE", "DENY_ONCE", "ALLOW_OWNER_ALWAYS", None]
    handler = ApprovalHandler(approver)
    accepted = await handler(None, elicitation())
    assert accepted.action == "accept"
    assert accepted.content == {"approval_choice": "ALLOW_ONCE"}
    for _ in range(3):  # explicit deny, a choice not offered, no answer
        assert (await handler(None, elicitation())).action == "decline"
    assert handler.declines == 3


@pytest.mark.asyncio
async def test_handler_never_asks_for_unknown_shapes():
    approver = AsyncMock(return_value="ALLOW_ONCE")
    handler = ApprovalHandler(approver)
    assert (await handler(None, elicitation(mode="url"))).action == "decline"
    approver.assert_not_awaited()


# ── error classification ──────────────────────────────────


def google_error(reason):
    data = result({"message": "sensitive-provider-body"}, error=True)
    return data.model_copy(
        update={
            "meta": {
                "google.com/error": {
                    "status": "FAILED_PRECONDITION",
                    "details": [{"reason": reason}],
                }
            }
        }
    )


@pytest.mark.asyncio
async def test_missing_capability_is_approval_required(adapter):
    client, session, _ = adapter
    session.call_tool.side_effect = MCPError(-32021, "sensitive-provider-body")
    with pytest.raises(ApprovalRequired) as caught:
        await client.get_metadata("pdf")
    assert "sensitive" not in str(caught.value)
    session.call_tool.side_effect = MCPError(-32603, "sensitive-provider-body")
    with pytest.raises(DriveError) as caught:
        await client.get_metadata("pdf")
    assert type(caught.value) is DriveError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "error"),
    [("UserDeniedAction", ApprovalDenied), ("AdminPolicyBlock", AdminPolicyBlocked)],
)
async def test_google_reasons_are_distinct_errors(adapter, reason, error):
    client, session, _ = adapter
    session.call_tool.return_value = google_error(reason)
    with pytest.raises(error) as caught:
        await client.get_metadata("pdf")
    assert "sensitive" not in str(caught.value)


@pytest.mark.asyncio
async def test_error_after_a_decline_without_meta_is_approval_denied(adapter):
    client, session, _ = adapter

    async def declined(*_args):
        await client.connection.approvals(None, elicitation())
        return result({"message": "sensitive-provider-body"}, error=True)

    session.call_tool.side_effect = declined
    with pytest.raises(ApprovalDenied):
        await client.get_metadata("pdf")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error"), [(401, AuthenticationRequired), (403, DriveError)]
)
async def test_http_status_during_a_call(adapter, status, error):
    client, session, _ = adapter
    failure = RuntimeError("sensitive-provider-body")
    failure.response = SimpleNamespace(status_code=status)
    session.call_tool.side_effect = ExceptionGroup("transport", [failure])
    with pytest.raises(error) as caught:
        await client.get_metadata("pdf")
    assert "sensitive" not in str(caught.value)


@pytest.mark.asyncio
async def test_search_drops_duplicates_across_pages(adapter):
    client, session, _ = adapter
    item = {"id": "pdf", "parentId": "folder", "mimeType": PDF_MIME}
    session.call_tool.side_effect = [
        result({"files": [item], "nextPageToken": "second"}),
        result({"files": [item]}),
    ]
    assert [f["id"] for f in await client.list_files()] == ["pdf"]


@pytest.mark.asyncio
async def test_search_missing_api_files_is_listing_incomplete(adapter):
    client, session, _ = adapter
    session.call_tool.return_value = result({"files": []})
    with pytest.raises(ListingIncomplete) as caught:
        await client.list_files()
    assert "0 of 1" in str(caught.value)


# ── session ───────────────────────────────────────────────


def fake_client(protocol=PROTOCOL_VERSION):
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.__aexit__.return_value = False
    client.protocol_version = protocol
    return client


def session_patches(client, http=None):
    http = http or AsyncMock()
    http.__aenter__.return_value = http
    http.__aexit__.return_value = False
    base = "job_matching.infrastructure.drive.google_drive_mcp"
    return (
        patch(f"{base}.httpx2.AsyncClient", return_value=http),
        patch(f"{base}.streamable_http_client", return_value="transport"),
        patch(f"{base}.Client", return_value=client),
    )


CREDENTIALS = SimpleNamespace(
    valid=True, token="synthetic-test-token", refresh_token="r"
)


@pytest.mark.asyncio
async def test_open_session_negotiates_2026_and_declines_by_default():
    client = fake_client()
    http_patch, transport_patch, client_patch = session_patches(client)
    with (
        http_patch as http_factory,
        transport_patch as transport,
        client_patch as factory,
    ):
        async with open_mcp_session(CREDENTIALS) as connection:
            assert connection.client is client
            assert connection.protocol == PROTOCOL_VERSION
        http_kwargs = http_factory.call_args.kwargs
        assert http_kwargs["follow_redirects"] is False
        assert isinstance(http_kwargs["auth"], GoogleBearerAuth)
        assert "headers" not in http_kwargs  # the token is never pinned in a header
        assert transport.call_args.kwargs["terminate_on_close"] is False
        kwargs = factory.call_args.kwargs
        assert kwargs["mode"] == "auto"
        assert kwargs["cache"] is None
        handler = kwargs["elicitation_callback"]
        assert handler is connection.approvals
        assert (await handler(None, elicitation())).action == "decline"


@pytest.mark.asyncio
async def test_open_session_refuses_a_legacy_protocol():
    http_patch, transport_patch, client_patch = session_patches(
        fake_client("2025-11-25")
    )
    with http_patch, transport_patch, client_patch, pytest.raises(BoundaryError):
        async with open_mcp_session(CREDENTIALS):
            pytest.fail("A legacy session cannot carry the approval capability")


@pytest.mark.asyncio
async def test_open_session_keeps_errors_from_the_callers_code():
    http_patch, transport_patch, client_patch = session_patches(fake_client())
    with http_patch, transport_patch, client_patch:
        with pytest.raises(ValueError, match="caller"):
            async with open_mcp_session(CREDENTIALS):
                raise ValueError("caller")
        with pytest.raises(ApprovalRequired):
            async with open_mcp_session(CREDENTIALS):
                raise ExceptionGroup("tg", [ApprovalRequired("fixed")])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error", "message"),
    [
        (401, AuthenticationRequired, "rejected the OAuth token"),
        (403, DriveError, "refused access"),
        (None, DriveError, "MCP session failed"),
    ],
)
async def test_open_session_setup_failures_are_fixed_messages(status, error, message):
    failure = RuntimeError("sensitive-provider-body")
    if status:
        failure.response = SimpleNamespace(status_code=status)
    client = fake_client()
    client.__aenter__.side_effect = ExceptionGroup("tg", [failure])
    http_patch, transport_patch, client_patch = session_patches(client)
    with http_patch, transport_patch, client_patch:
        with pytest.raises(error, match=message) as caught:
            async with open_mcp_session(CREDENTIALS):
                pytest.fail("Setup must fail")
    assert "sensitive" not in str(caught.value)


@pytest.mark.asyncio
async def test_open_session_rejects_bad_endpoint_and_missing_credentials():
    for credentials, endpoint, error in [
        (CREDENTIALS, "https://invalid.example/mcp", BoundaryError),
        (
            SimpleNamespace(valid=False, token=None, refresh_token=None),
            ENDPOINT,
            AuthenticationRequired,
        ),
    ]:
        with pytest.raises(error):
            async with open_mcp_session(credentials, endpoint):
                pytest.fail("Connection must be rejected")


# ── OAuth bearer ──────────────────────────────────────────


class FakeCredentials:
    def __init__(self, *, valid=True, refresh_token="r", fail=None):
        self.valid, self.refresh_token, self.fail = valid, refresh_token, fail
        self.token, self.refreshed = "old", 0

    def refresh(self, _request):
        if self.fail:
            raise self.fail
        self.refreshed += 1
        self.token, self.valid = f"new{self.refreshed}", True


async def run_flow(credentials, statuses):
    flow = GoogleBearerAuth(credentials).async_auth_flow(
        httpx2.Request("POST", ENDPOINT, content=b"{}")
    )
    headers = [(await flow.__anext__()).headers["Authorization"]]
    for status in statuses:
        try:
            request = await flow.asend(httpx2.Response(status))
        except StopAsyncIteration:
            break
        headers.append(request.headers["Authorization"])
    return headers


@pytest.mark.asyncio
async def test_bearer_refreshes_expired_token_before_sending():
    credentials = FakeCredentials(valid=False)
    assert await run_flow(credentials, [200]) == ["Bearer new1"]


@pytest.mark.asyncio
async def test_bearer_refreshes_once_on_401_and_resends():
    credentials = FakeCredentials()
    assert await run_flow(credentials, [401, 401]) == ["Bearer old", "Bearer new1"]
    assert credentials.refreshed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credentials",
    [
        FakeCredentials(valid=False, refresh_token=None),
        FakeCredentials(valid=False, fail=RefreshError("sensitive-provider-body")),
    ],
)
async def test_bearer_without_a_usable_refresh_needs_login(credentials):
    with pytest.raises(AuthenticationRequired) as caught:
        await run_flow(credentials, [])
    assert "sensitive" not in str(caught.value)
