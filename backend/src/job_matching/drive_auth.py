"""Authorize this machine's Google account for read-only Drive access.

    uv run python -m job_matching.drive_auth login   # first consent, or re-consent
    uv run python -m job_matching.drive_auth check   # reuse or refresh, no browser

A composition root like checkpoints: it loads <repo>/.env without overriding the
process environment and reuses the OAuth lifecycle in
infrastructure/drive/google_drive.py (client checks, scope checks, refresh and
atomic token storage). This module only supplies the browser consent step.
Output never includes the client secret, tokens, account or authorization URL.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.infrastructure.drive.google_drive import (
    AuthenticationRequired,
    DriveError,
    DriveSettings,
    authenticate,
)
from job_matching.infrastructure.mcp.errors import BoundaryError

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


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    root: Path = wiring.REPOSITORY_ROOT,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m job_matching.drive_auth")
    parser.add_argument("command", choices=("login", "check"))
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
        authenticate(
            settings.client_file,
            settings.token_file,
            project_id=settings.project_id,
            authorize=consent_in_browser if args.command == "login" else None,
        )
    except AuthenticationRequired:
        print(
            "error: no usable token; run: "
            "uv run python -m job_matching.drive_auth login",
            file=sys.stderr,
        )
        return 1
    except (BoundaryError, DriveError) as e:
        # Both carry fixed messages written in google_drive.py, never provider text.
        print(f"error: {e}", file=sys.stderr)
        return 1
    print("drive oauth: token ready (scope drive.readonly)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
