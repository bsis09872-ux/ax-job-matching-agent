"""Manage the PostgreSQL checkpoint tables.

    uv run python -m job_matching.checkpoints setup   # create or migrate (idempotent)
    uv run python -m job_matching.checkpoints check   # report without changing anything

A composition root like mcp_servers: it loads <repo>/.env without overriding the
process environment and reads DATABASE_URL. The application never creates tables
on start-up; run setup once per database and again after upgrading
langgraph-checkpoint-postgres. Output never includes the connection string.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.shared import aio
from job_matching.shared.config import CheckpointSettings
from job_matching.shared.errors import JobMatchingError

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"


def _describe(version: int | None, latest: int) -> str:
    if version is None:
        return f"checkpoint tables: missing (expected v{latest})"
    state = "current" if version == latest else "outdated"
    return f"checkpoint tables: v{version} of v{latest} ({state})"


def main(
    argv: Sequence[str] | None = None, *, env_file: Path | None = DEFAULT_ENV_FILE
) -> int:
    parser = argparse.ArgumentParser(prog="python -m job_matching.checkpoints")
    parser.add_argument("command", choices=("setup", "check"))
    args = parser.parse_args(argv)

    if env_file is not None:
        load_dotenv(env_file, override=False)
    try:
        settings = CheckpointSettings()
        url = settings.require_database_url()
        from job_matching.infrastructure.checkpoint import postgres

        action = (
            postgres.setup_schema if args.command == "setup" else postgres.schema_status
        )
        status = aio.run(action(url, timeout=settings.pool_timeout))
    except JobMatchingError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(_describe(status.version, status.latest))
    return 0 if status.current else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
