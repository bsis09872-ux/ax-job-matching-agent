"""Migrated PoC boundary tests plus offline service-adapter regressions."""

import hashlib
import json
from unittest.mock import Mock, patch

import pytest
from google.auth.exceptions import RefreshError

from job_matching.infrastructure.drive.google_drive import (
    AUTH_URI,
    ENDPOINT,
    MAX_BYTES,
    PDF_MIME,
    SCOPES,
    TOKEN_URI,
    AuthenticationRequired,
    BoundaryError,
    DriveError,
    DriveSettings,
    authenticate,
    choose_pdf,
    create_drive_service,
    download_pdf,
    file_filter,
    identifier,
    list_children,
    safe_error,
    validate_pdf,
    verify_pdf,
)
from job_matching.infrastructure.drive.google_drive_mcp import mcp_query, validate_call


def test_invalid_folder_cannot_inject_query():
    for value in ["root", "x' or trashed = false", "", "../file"]:
        with pytest.raises(BoundaryError):
            identifier(value)


def test_mcp_scope_and_write_boundaries():
    tools = {
        name: {"inputSchema": {"type": "object"}}
        for name in ["search_files", "get_file_metadata", "trash_file"]
    }
    cases = [
        ("trash_file", {"fileId": "inside"}),
        ("get_file_metadata", {"fileId": "outside", "excludeContentSnippets": True}),
        ("search_files", {"query": "trashed = false", "excludeContentSnippets": True}),
        (
            "search_files",
            {
                "query": "'folder' in ancestors and trashed = false",
                "excludeContentSnippets": True,
            },
        ),
        ("get_file_metadata", {"fileId": "inside"}),
    ]
    for name, arguments in cases:
        with pytest.raises(BoundaryError):
            validate_call(name, arguments, tools, {"inside"}, "folder")


def test_listing_paginates_and_never_follows_shortcuts():
    service = Mock()
    service.files.return_value.list.return_value.execute.side_effect = [
        {
            "files": [
                {
                    "id": "shortcut",
                    "name": "link",
                    "mimeType": "application/vnd.google-apps.shortcut",
                    "parents": ["folder"],
                }
            ],
            "nextPageToken": "page2",
        },
        {
            "files": [
                {
                    "id": "pdf",
                    "name": "synthetic.pdf",
                    "mimeType": "application/pdf",
                    "parents": ["folder"],
                }
            ]
        },
    ]
    assert len(list_children(service, "folder")) == 1
    calls = service.files.return_value.list.call_args_list
    assert len(calls) == 2
    assert all(
        c.kwargs["q"] == "'folder' in parents and " + file_filter() for c in calls
    )
    assert calls[1].kwargs["pageToken"] == "page2"


def test_listing_rejects_outside_result():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "outside", "parents": ["elsewhere"]}]
    }
    with pytest.raises(BoundaryError):
        list_children(service, "folder")


def test_subfolders_are_not_traversed():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [
            {
                "id": "nested",
                "name": "subfolder",
                "parents": ["folder"],
                "mimeType": "application/vnd.google-apps.folder",
            }
        ]
    }
    assert list_children(service, "folder") == []
    service.files.return_value.list.assert_called_once()


@pytest.mark.parametrize(
    "mime",
    ["application/vnd.google-apps.shortcut", "application/vnd.google-apps.folder"],
)
def test_download_rejects_shortcut_or_folder_before_metadata(mime):
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [
            {
                "id": "target",
                "name": "candidate",
                "parents": ["folder"],
                "mimeType": mime,
            }
        ]
    }
    with pytest.raises(BoundaryError):
        verify_pdf(service, "folder", "target")
    service.files.return_value.get.assert_not_called()
    service.files.return_value.get_media.assert_not_called()


def test_moved_file_is_rejected_before_metadata_or_download():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {"files": []}
    with pytest.raises(BoundaryError):
        verify_pdf(service, "folder", "moved")
    service.files.return_value.get.assert_not_called()
    service.files.return_value.get_media.assert_not_called()


def test_move_between_list_and_metadata_is_rejected():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [
            {
                "id": "target",
                "name": "synthetic.pdf",
                "parents": ["folder"],
                "mimeType": "application/pdf",
            }
        ]
    }
    service.files.return_value.get.return_value.execute.return_value = {
        "id": "target",
        "parents": ["outside"],
        "mimeType": "application/pdf",
        "size": "10",
    }
    with pytest.raises(BoundaryError):
        verify_pdf(service, "folder", "target")
    service.files.return_value.get_media.assert_not_called()


def test_mcp_query_is_direct_child_only():
    query = mcp_query("folder")
    assert query.startswith("parentId = 'folder' and ")
    assert "ancestors" not in query
    assert "application/vnd.google-apps.shortcut" in query


def test_duplicate_synthetic_names_are_not_guessed():
    file = {"name": "synthetic.pdf", "mimeType": "application/pdf"}
    with pytest.raises(BoundaryError):
        choose_pdf([file, file], "synthetic.pdf")


def test_exception_does_not_expose_secret():
    assert "secret" not in json.dumps(safe_error(ValueError("secret")))


def test_explicit_pdf_id_must_be_in_inventory():
    files = [{"id": "inside", "name": "synthetic.pdf", "mimeType": "application/pdf"}]
    assert choose_pdf(files, None, "inside") == files[0]
    assert choose_pdf(files, None, "outside") is None


@pytest.fixture
def oauth_files(tmp_path):
    client = tmp_path / "credentials.json"
    token = tmp_path / "token.json"
    config = {
        "auth_uri": AUTH_URI,
        "token_uri": TOKEN_URI,
        "client_id": "test-client",
        "client_secret": "test-secret",
        "project_id": "test-project",
    }
    stored = {
        "scopes": SCOPES,
        "token_uri": TOKEN_URI,
        "client_id": "test-client",
        "client_secret": "test-secret",
        "refresh_token": "test-refresh",
    }
    client.write_text(json.dumps({"installed": config}))
    token.write_text(json.dumps(stored))
    credentials = Mock(
        valid=True,
        scopes=SCOPES,
        granted_scopes=SCOPES,
        token_uri=TOKEN_URI,
        client_id="test-client",
        client_secret="test-secret",
        refresh_token="test-refresh",
    )
    credentials.to_json.return_value = json.dumps(stored)
    return client, token, credentials


def test_valid_token_reused_without_refresh_or_browser(oauth_files):
    client, token, creds = oauth_files
    original = token.read_bytes()
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info",
            return_value=creds,
        ),
        patch(
            "job_matching.infrastructure.drive.google_drive.InstalledAppFlow"
        ) as flow,
    ):
        assert authenticate(client, token) is creds
    creds.refresh.assert_not_called()
    flow.from_client_config.assert_not_called()
    assert token.read_bytes() == original


def test_expired_token_refreshed_and_saved(oauth_files):
    client, token, creds = oauth_files
    creds.valid = False
    creds.refresh.side_effect = lambda _request: setattr(creds, "valid", True)
    with patch(
        "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info",
        return_value=creds,
    ):
        assert authenticate(client, token) is creds
    creds.refresh.assert_called_once()
    assert json.loads(token.read_text())["scopes"] == SCOPES
    assert not list(token.parent.glob(".oauth-*.tmp"))


def test_failed_refresh_requires_user_auth(oauth_files):
    client, token, creds = oauth_files
    original = token.read_bytes()
    creds.valid = False
    creds.refresh.side_effect = RefreshError("sensitive provider message")
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info",
            return_value=creds,
        ),
        pytest.raises(AuthenticationRequired),
    ):
        authenticate(client, token)
    assert token.read_bytes() == original


def test_broader_existing_scope_is_rejected(oauth_files):
    client, token, _ = oauth_files
    stored = json.loads(token.read_text())
    stored["scopes"] = ["https://www.googleapis.com/auth/drive"]
    token.write_text(json.dumps(stored))
    with pytest.raises(BoundaryError):
        authenticate(client, token)


def test_initial_oauth_requires_explicit_authorization_callback(oauth_files):
    client, token, creds = oauth_files
    token.unlink()
    with pytest.raises(AuthenticationRequired):
        authenticate(client, token)
    assert not token.exists()
    authorize = Mock(return_value=creds)
    with patch(
        "job_matching.infrastructure.drive.google_drive.InstalledAppFlow.from_client_config"
    ) as factory:
        assert (
            authenticate(client, token, project_id="test-project", authorize=authorize)
            is creds
        )
        authorize.assert_called_once_with(factory.return_value)
        assert factory.call_args.args[1] == SCOPES
    assert token.exists()


@pytest.mark.parametrize(
    "key,value",
    [
        ("client_id", "other-client"),
        ("client_secret", "other-secret"),
        ("token_uri", "https://invalid.example/token"),
        ("scopes", "drive"),
    ],
)
def test_token_identity_and_endpoint_rejected_before_refresh(oauth_files, key, value):
    client, token, _ = oauth_files
    stored = json.loads(token.read_text())
    stored[key] = value
    token.write_text(json.dumps(stored))
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info"
        ) as load,
        pytest.raises(BoundaryError),
    ):
        authenticate(client, token)
    load.assert_not_called()


def test_wrong_project_and_client_endpoint_rejected(oauth_files):
    client, token, _ = oauth_files
    with pytest.raises(BoundaryError):
        authenticate(client, token, project_id="other-project")
    config = json.loads(client.read_text())
    config["installed"]["auth_uri"] = "https://invalid.example/auth"
    client.write_text(json.dumps(config))
    with pytest.raises(BoundaryError):
        authenticate(client, token)


def test_expanded_granted_scope_not_persisted(oauth_files):
    client, token, creds = oauth_files
    before = token.read_bytes()
    creds.valid = False
    creds.refresh.side_effect = lambda _: setattr(creds, "valid", True)
    creds.granted_scopes = SCOPES + ["unexpected-scope"]
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info",
            return_value=creds,
        ),
        pytest.raises(BoundaryError),
    ):
        authenticate(client, token)
    assert token.read_bytes() == before


def test_oauth_provider_exception_is_redacted(oauth_files):
    client, token, creds = oauth_files
    creds.valid = False
    creds.refresh.side_effect = RuntimeError("do-not-expose-this-response")
    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.Credentials.from_authorized_user_info",
            return_value=creds,
        ),
        pytest.raises(DriveError) as caught,
    ):
        authenticate(client, token)
    assert "do-not-expose" not in str(caught.value)


def test_settings_use_environment_without_loading_dotenv(tmp_path):
    (tmp_path / ".env").write_text("GOOGLE_DRIVE_FOLDER_ID=untrusted-file-value")
    env = {
        "GOOGLE_DRIVE_FOLDER_ID": "configured-folder",
        "GOOGLE_CLOUD_PROJECT": "test-project",
    }
    settings = DriveSettings.from_env(tmp_path, env)
    assert settings.folder_id == "configured-folder"
    assert settings.client_file == tmp_path / "secrets/credentials.json"
    assert settings.mcp_url == ENDPOINT
    assert env == {
        "GOOGLE_DRIVE_FOLDER_ID": "configured-folder",
        "GOOGLE_CLOUD_PROJECT": "test-project",
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"GOOGLE_DRIVE_FOLDER_ID": "root"},
        {"GOOGLE_DRIVE_FOLDER_ID": ""},
        {"GOOGLE_CLOUD_PROJECT": ""},
        {"GOOGLE_DRIVE_MCP_URL": "https://invalid.example/mcp"},
        {"GOOGLE_OAUTH_CLIENT_FILE": "../credentials.json"},
        {"GOOGLE_OAUTH_TOKEN_FILE": "secrets/credentials.json"},
    ],
)
def test_settings_reject_unbounded_configuration(tmp_path, extra):
    env = {
        "GOOGLE_DRIVE_FOLDER_ID": "folder",
        "GOOGLE_CLOUD_PROJECT": "project",
        **extra,
    }
    with pytest.raises(BoundaryError):
        DriveSettings.from_env(tmp_path, env)


@pytest.mark.parametrize(
    "response",
    [
        {"files": [], "incompleteSearch": True},
        {"files": "invalid"},
        {"files": [{"id": "one", "parents": "folder"}]},
    ],
)
def test_bad_api_listing_fails_closed(response):
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = response
    with pytest.raises(BoundaryError):
        list_children(service, "folder")


def test_api_repeated_cursor_rejected():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [],
        "nextPageToken": "same",
    }
    with pytest.raises(BoundaryError):
        list_children(service, "folder")
    assert service.files.return_value.list.call_count == 2


@pytest.fixture
def pdf_service():
    data = b"%PDF-1.7\nsynthetic test bytes"
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "pdf", "mimeType": PDF_MIME, "parents": ["folder"]}]
    }
    metadata = {
        "id": "pdf",
        "mimeType": PDF_MIME,
        "parents": ["folder"],
        "size": str(len(data)),
        "md5Checksum": hashlib.md5(data, usedforsecurity=False).hexdigest(),
    }
    service.files.return_value.get.return_value.execute.return_value = metadata
    return service, data, metadata


def test_api_download_returns_bytes_without_artifacts(
    pdf_service, tmp_path, monkeypatch
):
    service, data, _ = pdf_service
    monkeypatch.chdir(tmp_path)

    def downloader(buffer, _request, **kwargs):
        assert kwargs["chunksize"] == 256 * 1024
        return Mock(next_chunk=lambda: (buffer.write(data), True))

    with patch(
        "job_matching.infrastructure.drive.google_drive.MediaIoBaseDownload",
        side_effect=downloader,
    ):
        assert download_pdf(service, "folder", "pdf") == data
    assert not list(tmp_path.iterdir())


def test_api_download_size_guard_stops_stream(pdf_service):
    service, _, _ = pdf_service

    def downloader(buffer, _request, **_kwargs):
        return Mock(next_chunk=lambda: (buffer.seek(MAX_BYTES + 1), False))

    with (
        patch(
            "job_matching.infrastructure.drive.google_drive.MediaIoBaseDownload",
            side_effect=downloader,
        ),
        pytest.raises(BoundaryError),
    ):
        download_pdf(service, "folder", "pdf")


@pytest.mark.parametrize("size", ["invalid", "0", str(MAX_BYTES + 1), True])
def test_pdf_metadata_size_guard_precedes_download(pdf_service, size):
    service, _, metadata = pdf_service
    metadata["size"] = size
    with pytest.raises(BoundaryError):
        download_pdf(service, "folder", "pdf")
    service.files.return_value.get_media.assert_not_called()


def test_pdf_bytes_size_and_checksum_validation(pdf_service):
    _, data, metadata = pdf_service
    assert validate_pdf(data, metadata) == data
    for bad in [b"not a pdf", data + b"extra", data[:-1] + b"X"]:
        with pytest.raises(BoundaryError):
            validate_pdf(bad, metadata)


def test_drive_client_uses_timeout_without_discovery_cache():
    with (
        patch("job_matching.infrastructure.drive.google_drive.build") as build,
        patch("job_matching.infrastructure.drive.google_drive.AuthorizedHttp"),
        patch("job_matching.infrastructure.drive.google_drive.Http") as http,
    ):
        create_drive_service(Mock())
        http.assert_called_once_with(timeout=45)
        assert build.call_args.kwargs["cache_discovery"] is False


def test_real_credentials_deserialization_without_network(oauth_files):
    from datetime import datetime, timedelta

    client, token, _ = oauth_files
    stored = json.loads(token.read_text())
    stored.update(
        token="synthetic-token",
        expiry=(datetime.now() + timedelta(days=1)).isoformat() + "Z",
    )
    token.write_text(json.dumps(stored))
    before = token.read_bytes()
    creds = authenticate(client, token)
    assert creds.valid
    assert creds.client_id == "test-client"
    assert token.read_bytes() == before


def test_api_empty_response_is_empty_inventory():
    service = Mock()
    service.files.return_value.list.return_value.execute.return_value = {}
    assert list_children(service, "folder") == []


def test_offline_guard_blocks_external_and_application_loopback():
    import socket

    for host in ("203.0.113.1", "127.0.0.1"):
        with (
            socket.socket() as sock,
            pytest.raises(AssertionError, match="Network access"),
        ):
            sock.connect((host, 443))
