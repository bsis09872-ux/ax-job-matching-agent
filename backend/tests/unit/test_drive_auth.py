import json
from unittest.mock import Mock, patch

import pytest

from job_matching import drive_auth
from job_matching.infrastructure.drive.google_drive import (
    AUTH_URI,
    SCOPES,
    TOKEN_URI,
    AuthenticationRequired,
    DriveError,
)

SECRET = "test-secret-do-not-print"
FACTORY = (
    "job_matching.infrastructure.drive.google_drive.InstalledAppFlow.from_client_config"
)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A fake repository root with a client file and the Drive settings set."""
    (tmp_path / "secrets").mkdir()
    client = {
        "auth_uri": AUTH_URI,
        "token_uri": TOKEN_URI,
        "client_id": "test-client",
        "client_secret": SECRET,
        "project_id": "test-project",
    }
    (tmp_path / "secrets" / "credentials.json").write_text(
        json.dumps({"installed": client})
    )
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-project")
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "test-folder")
    return tmp_path


def granted():
    stored = {
        "scopes": SCOPES,
        "token_uri": TOKEN_URI,
        "client_id": "test-client",
        "client_secret": SECRET,
        "refresh_token": "test-refresh",
    }
    creds = Mock(
        valid=True,
        scopes=SCOPES,
        granted_scopes=SCOPES,
        token_uri=TOKEN_URI,
        client_id="test-client",
        client_secret=SECRET,
        token="test-access-token",
    )
    creds.to_json.return_value = json.dumps(stored)
    return creds


def test_login_runs_browser_consent_and_stores_the_token(repo, capsys):
    flow = Mock()
    flow.run_local_server.return_value = granted()
    with patch(FACTORY, return_value=flow) as factory:
        assert drive_auth.main(["login"], env_file=None, root=repo) == 0
    assert factory.call_args.args[1] == SCOPES
    assert flow.run_local_server.call_count == 1
    assert (repo / "secrets" / "token.json").exists()
    out = capsys.readouterr()
    assert "token ready" in out.out
    for leaked in (SECRET, "test-refresh", "test-access-token", "test-client"):
        assert leaked not in out.out + out.err


def test_login_reuses_a_valid_token_without_opening_the_browser(repo):
    with (
        patch.object(drive_auth, "authenticate") as auth,
        patch(FACTORY) as factory,
    ):
        assert drive_auth.main(["login"], env_file=None, root=repo) == 0
    # The lifecycle decides; the callback is only offered, never called here.
    assert auth.call_args.kwargs["authorize"] is drive_auth.consent_in_browser
    assert auth.call_args.kwargs["project_id"] == "test-project"
    factory.assert_not_called()


def test_check_never_offers_browser_consent(repo, capsys):
    with patch.object(
        drive_auth, "authenticate", side_effect=AuthenticationRequired("x")
    ) as auth:
        assert drive_auth.main(["check"], env_file=None, root=repo) == 1
    assert auth.call_args.kwargs["authorize"] is None
    assert "drive_auth login" in capsys.readouterr().err


def test_missing_client_file_stops_before_authenticating(repo, capsys):
    (repo / "secrets" / "credentials.json").unlink()
    with patch.object(drive_auth, "authenticate") as auth:
        assert drive_auth.main(["login"], env_file=None, root=repo) == 1
    auth.assert_not_called()
    assert "local-google-drive-guide" in capsys.readouterr().err


def test_credential_paths_outside_secrets_are_refused(repo, monkeypatch, capsys):
    monkeypatch.setenv("GOOGLE_OAUTH_TOKEN_FILE", "token.json")
    with patch.object(drive_auth, "authenticate") as auth:
        assert drive_auth.main(["login"], env_file=None, root=repo) == 1
    auth.assert_not_called()
    assert "secrets directory" in capsys.readouterr().err


def test_failures_print_only_the_fixed_message(repo, capsys):
    with patch.object(
        drive_auth, "authenticate", side_effect=DriveError("OAuth refresh failed")
    ):
        assert drive_auth.main(["check"], env_file=None, root=repo) == 1
    assert capsys.readouterr().err.strip() == "error: OAuth refresh failed"


def test_env_file_is_loaded_without_overriding_the_process(repo, monkeypatch):
    env = repo / ".env"
    env.write_text("GOOGLE_CLOUD_PROJECT=from-file\n", encoding="utf-8")
    with patch.object(drive_auth, "authenticate") as auth:
        drive_auth.main(["check"], env_file=env, root=repo)
    assert auth.call_args.kwargs["project_id"] == "test-project"


def test_consent_uses_a_free_loopback_port_and_hides_the_url():
    flow = Mock()
    drive_auth.consent_in_browser(flow)
    kwargs = flow.run_local_server.call_args.kwargs
    assert kwargs["port"] == 0
    assert kwargs["bind_addr"] == "127.0.0.1"
    assert kwargs["prompt"] == "consent"
    assert kwargs["timeout_seconds"] > 0
    # The default message prints the authorization URL, which carries the client.
    assert "{url}" not in kwargs["authorization_prompt_message"]
