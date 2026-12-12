"""Read-only Google Drive access and explicit OAuth lifecycle helpers."""

import hashlib
import io
import json
import os
import re
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from httplib2 import Http

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
ENDPOINT = "https://drivemcp.googleapis.com/mcp/v1"
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
PDF_MIME = "application/pdf"
MAX_BYTES = 20 * 1024 * 1024


class BoundaryError(Exception):
    """Configuration, identity, content or scope validation failed."""


class AuthenticationRequired(Exception):
    """The caller must explicitly obtain user authorization."""


class DriveError(Exception):
    """An external operation failed; messages contain no provider response body."""


def safe_error(exc: BaseException) -> dict[str, Any]:
    """Return diagnostic types/status only, never exception text or credentials."""
    if isinstance(exc, BaseExceptionGroup):
        return {
            "type": type(exc).__name__,
            "causes": [safe_error(e) for e in exc.exceptions],
        }
    result = {"type": type(exc).__name__}
    status = getattr(getattr(exc, "resp", None), "status", None)
    status = status or getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        result["http_status"] = status
    return result


def identifier(value: str) -> str:
    """Accept a concrete Drive identifier, never the unrestricted root alias."""
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", value)
        or value == "root"
    ):
        raise BoundaryError("Invalid Drive identifier")
    return value


@dataclass(frozen=True)
class DriveSettings:
    """Deployment settings; no real resource identifiers are stored in source."""

    folder_id: str
    project_id: str
    client_file: Path
    token_file: Path
    mcp_url: str = ENDPOINT

    @classmethod
    def from_env(
        cls, base_dir: Path, environ: Mapping[str, str] | None = None
    ) -> "DriveSettings":
        """Read process settings without loading or overwriting any .env file."""
        env = os.environ if environ is None else environ
        folder = identifier(env.get("GOOGLE_DRIVE_FOLDER_ID", ""))
        project = env.get("GOOGLE_CLOUD_PROJECT", "").strip()
        endpoint = env.get("GOOGLE_DRIVE_MCP_URL", ENDPOINT)
        if not project or endpoint != ENDPOINT:
            raise BoundaryError("Missing project or unexpected MCP endpoint")
        root = base_dir.resolve()
        secrets = root / "secrets"
        paths = []
        for key, default in (
            ("GOOGLE_OAUTH_CLIENT_FILE", "secrets/credentials.json"),
            ("GOOGLE_OAUTH_TOKEN_FILE", "secrets/token.json"),
        ):
            path = (root / env.get(key, default)).resolve()
            if path == secrets or not path.is_relative_to(secrets):
                raise BoundaryError(
                    "Credential files must be inside the local secrets directory"
                )
            paths.append(path)
        if paths[0] == paths[1]:
            raise BoundaryError("Client and token paths must differ")
        return cls(folder, project, *paths, endpoint)


def _json_file(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ValueError):
        raise BoundaryError("Invalid OAuth configuration file") from None


def _save_token(path: Path, credentials: Credentials) -> None:
    """Atomically replace the local token, using a private temporary file."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".oauth-",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(credentials.to_json())
        temporary.replace(path)
    except OSError:
        raise DriveError("Could not persist OAuth token") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def authenticate(
    client_path: Path,
    token_path: Path,
    *,
    project_id: str | None = None,
    authorize: Callable[[InstalledAppFlow], Credentials] | None = None,
) -> Credentials:
    """Reuse/refresh a token; initial consent requires an explicit caller callback.

    This helper never launches a browser by itself. The callback owns the user
    authorization interaction and returns the resulting Credentials object.
    """
    if client_path.resolve() == token_path.resolve():
        raise BoundaryError("Client and token paths must differ")
    client = _json_file(client_path).get("installed", {})
    if (
        not isinstance(client, dict)
        or client.get("auth_uri") != AUTH_URI
        or client.get("token_uri") != TOKEN_URI
        or not client.get("client_id")
        or not client.get("client_secret")
    ):
        raise BoundaryError("Unexpected OAuth client configuration")
    if project_id is not None and client.get("project_id") != project_id:
        raise BoundaryError("OAuth project does not match configuration")
    credentials = None
    changed = False
    if token_path.exists():
        stored = _json_file(token_path)
        if (
            stored.get("client_id") != client["client_id"]
            or stored.get("client_secret") != client["client_secret"]
            or stored.get("token_uri") != TOKEN_URI
            or not isinstance(stored.get("scopes"), list)
            or set(stored["scopes"]) != set(SCOPES)
        ):
            raise BoundaryError("Stored token identity, endpoint or scope differs")
        try:
            credentials = Credentials.from_authorized_user_info(stored, SCOPES)
        except (ValueError, TypeError):
            raise BoundaryError("Invalid stored OAuth token") from None
    if credentials and not credentials.valid and credentials.refresh_token:
        try:
            credentials.refresh(Request())
            changed = True
        except RefreshError:
            credentials = None
        except Exception:
            raise DriveError("OAuth refresh failed") from None
    if credentials is None or not credentials.valid:
        if authorize is None:
            raise AuthenticationRequired("Explicit user authorization is required")
        try:
            flow = InstalledAppFlow.from_client_config({"installed": client}, SCOPES)
            credentials = authorize(flow)
        except Exception:
            raise DriveError("OAuth authorization failed") from None
        changed = True
    if (
        not credentials.valid
        or credentials.client_id != client["client_id"]
        or credentials.client_secret != client["client_secret"]
        or credentials.token_uri != TOKEN_URI
    ):
        raise BoundaryError("Unexpected authorized credentials")
    if set(credentials.scopes or []) != set(SCOPES) or (
        credentials.granted_scopes is not None
        and set(credentials.granted_scopes) != set(SCOPES)
    ):
        raise BoundaryError("Unexpected granted scopes")
    if changed:
        _save_token(token_path, credentials)
    return credentials


def create_drive_service(credentials: Credentials) -> Any:
    """Create the Drive API client with a bounded timeout and no disk cache."""
    try:
        return build(
            "drive",
            "v3",
            http=AuthorizedHttp(credentials, http=Http(timeout=45)),
            cache_discovery=False,
        )
    except Exception:
        raise DriveError("Drive client initialization failed") from None


def file_filter() -> str:
    return f"trashed = false and mimeType != '{FOLDER_MIME}' and mimeType != '{SHORTCUT_MIME}'"


def list_children(service: Any, folder: str) -> list[dict[str, Any]]:
    """List direct children only; reject incomplete, repeated or escaped pages."""
    identifier(folder)
    items, token, tokens, seen = [], None, set(), set()
    while True:
        try:
            result = (
                service.files()
                .list(
                    q=f"'{folder}' in parents and {file_filter()}",
                    fields="nextPageToken,incompleteSearch,files(id,name,mimeType,parents,size,trashed)",
                    pageSize=100,
                    pageToken=token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
        except Exception:
            raise DriveError("Drive listing failed") from None
        if (
            not isinstance(result, dict)
            or result.get("incompleteSearch")
            or not isinstance(result.get("files", []), list)
        ):
            raise BoundaryError("Incomplete or invalid Drive listing")
        for item in result.get("files", []):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("parents"), list)
                or folder not in item["parents"]
            ):
                raise BoundaryError("Server returned an out-of-folder item")
            if item.get("mimeType") in {FOLDER_MIME, SHORTCUT_MIME} or item.get(
                "trashed"
            ):
                continue
            file_id = identifier(item.get("id"))
            if file_id in seen:
                raise BoundaryError("Duplicate Drive listing identity")
            seen.add(file_id)
            items.append(item)
        token = result.get("nextPageToken")
        if not token:
            return items
        if not isinstance(token, str) or token in tokens:
            raise BoundaryError("Invalid or repeated page token")
        tokens.add(token)


def verify_pdf(service: Any, folder: str, file_id: str) -> dict[str, Any]:
    """Refresh folder membership and metadata immediately before downloading."""
    identifier(file_id)
    matches = [item for item in list_children(service, folder) if item["id"] == file_id]
    if len(matches) != 1 or matches[0].get("mimeType") != PDF_MIME:
        raise BoundaryError(
            "PDF is not a current direct child of the configured folder"
        )
    try:
        fresh = (
            service.files()
            .get(
                fileId=file_id,
                fields="id,mimeType,parents,size,md5Checksum,trashed",
                supportsAllDrives=True,
            )
            .execute()
        )
    except Exception:
        raise DriveError("Drive metadata request failed") from None
    try:
        valid_size = (
            not isinstance(fresh.get("size"), bool)
            and 0 < int(fresh.get("size", 0)) <= MAX_BYTES
        )
    except (AttributeError, ValueError, TypeError):
        valid_size = False
    if (
        not valid_size
        or fresh.get("id") != file_id
        or fresh.get("mimeType") != PDF_MIME
        or fresh.get("trashed")
        or not isinstance(fresh.get("parents"), list)
        or folder not in fresh["parents"]
    ):
        raise BoundaryError("PDF moved, changed or exceeded size limit")
    return fresh


def choose_pdf(
    items: list[dict[str, Any]], name: str | None = None, file_id: str | None = None
) -> dict[str, Any] | None:
    """Choose an explicit PDF identity/name without guessing on duplicates."""
    if file_id is not None:
        identifier(file_id)
    matches = [
        f
        for f in items
        if f.get("mimeType") == PDF_MIME
        and (
            f.get("id") == file_id
            if file_id
            else name is not None and f.get("name") == name
        )
    ]
    if len(matches) > 1:
        raise BoundaryError("Ambiguous PDF selection")
    return matches[0] if matches else None


def validate_pdf(data: bytes, metadata: Mapping[str, Any] | None = None) -> bytes:
    """Validate bytes in memory; never write downloaded content to disk."""
    if (
        not isinstance(data, bytes)
        or len(data) > MAX_BYTES
        or not data.startswith(b"%PDF-")
    ):
        raise BoundaryError("Unexpected or oversized PDF")
    if metadata is not None:
        if len(data) != int(metadata["size"]):
            raise BoundaryError("PDF size changed during download")
        if (
            metadata.get("md5Checksum")
            and hashlib.md5(data, usedforsecurity=False).hexdigest()
            != metadata["md5Checksum"]
        ):
            raise BoundaryError("PDF checksum changed during download")
    return data


def download_pdf(service: Any, folder: str, file_id: str) -> bytes:
    """Download a verified direct-child PDF with a bounded in-memory buffer."""
    metadata = verify_pdf(service, folder, file_id)
    buffer = io.BytesIO()
    try:
        downloader = MediaIoBaseDownload(
            buffer,
            service.files().get_media(fileId=file_id, supportsAllDrives=True),
            chunksize=256 * 1024,
        )
        done = False
        while not done:
            _, done = downloader.next_chunk()
            if buffer.tell() > MAX_BYTES:
                raise BoundaryError("Download exceeded size limit")
    except BoundaryError:
        raise
    except Exception:
        raise DriveError("Drive download failed") from None
    return validate_pdf(buffer.getvalue(), metadata)
