"""Authorize this machine's Google account for read-only Drive access, and verify it end to end.

    uv run python -m job_matching.drive_auth login    # first consent, or re-consent
    uv run python -m job_matching.drive_auth check    # reuse or refresh, no browser
    uv run python -m job_matching.drive_auth verify   # MCP list + download + checksum
        [--approve]       ask on this terminal when Google requests approval
        [--api-fallback]  use the Drive API for files MCP cannot serve

A composition root like checkpoints: it loads <repo>/.env without overriding the
process environment and reuses the OAuth lifecycle in
infrastructure/drive/google_drive.py (client checks, scope checks, refresh and
atomic token storage). This module only supplies the browser consent step and
the terminal approval prompt.
Output never includes the client secret, tokens, account, authorization URL,
file names or file IDs. With --approve, Google's approval text is shown on the
terminal to the person deciding; it is not logged.
"""

import argparse
import asyncio
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.infrastructure.drive.google_drive import (
    AuthenticationRequired,
    DriveError,
    DriveSettings,
    authenticate,
    create_drive_service,
)
from job_matching.infrastructure.drive.google_drive_mcp import (
    ApprovalRequest,
    DriveMCP,
    deny_all,
    open_mcp_session,
)
from job_matching.infrastructure.drive.source import DriveDocumentSource
from job_matching.infrastructure.mcp.errors import BoundaryError
from job_matching.shared import aio

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"

PROMPT = "Complete the Google consent in the browser window that just opened."
SUCCESS = "Authorization finished. You can close this window."
CONSENT_TIMEOUT_SECONDS = 300


def consent_in_browser(flow):
    """Run the loopback consent on a free local port and return the credentials.

    prompt=consent asks Google for a refresh token again even when this account
    consented before, so a deleted token.json can always be rebuilt.
    """
    return flow.run_local_server(
        host="localhost",
        bind_addr="127.0.0.1",
        port=0,
        open_browser=True,
        authorization_prompt_message=PROMPT,
        success_message=SUCCESS,
        timeout_seconds=CONSENT_TIMEOUT_SECONDS,
        prompt="consent",
    )


async def ask_on_terminal(request: ApprovalRequest) -> str | None:
    """Show Google's approval prompt to the person at the terminal. Enter = deny."""
    print("\nGoogle Drive asks for approval:")
    print(request.message)
    for number, (choice, label) in enumerate(
        zip(request.choices, request.labels, strict=True), 1
    ):
        print(f"  {number}. {choice} ({label})")
    raw = await asyncio.to_thread(input, "Choice number (Enter = deny): ")
    try:
        return request.choices[int(raw) - 1] if int(raw) > 0 else None
    except (ValueError, IndexError):
        return None


async def verify(
    settings: DriveSettings, credentials, *, approve: bool, api_fallback: bool
) -> int:
    """List the folder and download every PDF; each download is checked against
    the Drive API's size and MD5 before it is counted."""
    service = create_drive_service(credentials)
    approver = ask_on_terminal if approve else deny_all
    failures: Counter[str] = Counter()
    async with open_mcp_session(
        credentials, settings.mcp_url, approver=approver
    ) as connection:
        drive = DriveMCP(connection, service, settings.folder_id)
        await drive.discover()
        source = DriveDocumentSource(
            drive, service, settings.folder_id, api_fallback=api_fallback
        )
        refs = await source.list_pdfs()
        for ref in refs:
            try:
                await source.fetch(ref)
            except (BoundaryError, DriveError) as e:
                failures[type(e).__name__] += 1
        counts = source.counts()
        print(f"protocol: {connection.protocol}")
        print(f"listing: {source.listed_by} ({len(refs)} PDF)")
        print(
            f"downloaded and checksum-verified: mcp {counts['mcp']}, "
            f"api {counts['api']}, failed {sum(failures.values())}"
        )
        for name, count in sorted(failures.items()):
            print(f"  failed with {name}: {count}")
    return 0 if refs and not failures else 1


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    root: Path = wiring.REPOSITORY_ROOT,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m job_matching.drive_auth")
    parser.add_argument("command", choices=("login", "check", "verify"))
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--api-fallback", action="store_true")
    args = parser.parse_args(argv)

    if env_file is not None:
        load_dotenv(env_file, override=False)
    try:
        settings = DriveSettings.from_env(root)
        if not settings.client_file.is_file():
            print(
                "error: OAuth client file is missing; see "
                "guides/local-google-drive-guide.md",
                file=sys.stderr,
            )
            return 1
        credentials = authenticate(
            settings.client_file,
            settings.token_file,
            project_id=settings.project_id,
            authorize=consent_in_browser if args.command == "login" else None,
        )
        if args.command == "verify":
            return aio.run(
                verify(
                    settings,
                    credentials,
                    approve=args.approve,
                    api_fallback=args.api_fallback,
                )
            )
    except AuthenticationRequired:
        print(
            "error: no usable token; run: "
            "uv run python -m job_matching.drive_auth login",
            file=sys.stderr,
        )
        return 1
    except (BoundaryError, DriveError) as e:
        # All carry fixed messages written in the drive adapters, never provider text.
        print(f"error: {e}", file=sys.stderr)
        return 1
    print("drive oauth: token ready (scope drive.readonly)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
