"""Compare the Notion card database with the card design and add what is missing.

    uv run python -m job_matching.notion_schema            # dry-run (default)
    uv run python -m job_matching.notion_schema --apply    # DEV only, after approval

A composition root like checkpoints: it loads <repo>/.env without overriding the
process environment and reads the NOTION_ENV pair (shared.config.NotionSettings).
The dry-run only reads. ``--apply`` adds missing properties and nothing else: it
never deletes, renames or retypes a property and leaves existing select options
alone. It refuses unless NOTION_ENV=dev, before any Notion client is built, and
stops when a property has the wrong type. Output carries the environment name,
property names, types and options only, never a token, an ID or a page value.

Exit codes: 0 schema matches the design · 1 error · 2 changes pending (dry-run,
or options left for a person) · 3 refused or blocked (not DEV, wrong type).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.shared import aio
from job_matching.shared.config import NotionSettings, NotionTarget
from job_matching.shared.errors import JobMatchingError

if TYPE_CHECKING:
    import httpx2

    from job_matching.infrastructure.notion.schema import SchemaDiff

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"
APPLY_ENVIRONMENT = "dev"

OK, ERROR, PENDING, REFUSED = 0, 1, 2, 3


def _same_id(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return a.strip().lower().replace("-", "") == b.strip().lower().replace("-", "")


def refusal(settings: NotionSettings, target: NotionTarget) -> str | None:
    """Why ``--apply`` may not run against this target, or None if it may."""
    if target.environment != APPLY_ENVIRONMENT:
        return (
            f"--apply runs only with NOTION_ENV={APPLY_ENVIRONMENT} "
            f"(got {target.environment}); PROD schema changes are not allowed here"
        )
    if _same_id(target.database_id, settings.prod_database_id):
        return "NOTION_DEV_DATABASE_ID is the same database as NOTION_PROD_DATABASE_ID"
    return None


def render(diff: "SchemaDiff", *, environment: str, mode: str) -> list[str]:
    from job_matching.infrastructure.notion.schema import plan

    items = plan(diff)
    lines = [f"notion card schema · environment: {environment} · mode: {mode}"]
    if not items:
        lines.append("  nothing to do: every property matches the card design")
    for item in items:
        line = f"  {item.action:<8} {item.name} ({item.type})"
        lines.append(f"{line} — {item.detail}" if item.detail else line)
    counts = {
        a: sum(i.action == a for i in items) for a in ("add", "blocked", "manual")
    }
    lines.append(
        f"summary: add {counts['add']} · blocked {counts['blocked']} · "
        f"manual {counts['manual']}"
    )
    return lines


def _status(diff: "SchemaDiff") -> int:
    if diff.wrong_type:
        return REFUSED
    return OK if diff.ok else PENDING


async def _dry_run(target: NotionTarget, transport) -> "SchemaDiff":
    from job_matching.infrastructure.notion.card_writer import check_schema
    from job_matching.infrastructure.notion.rest import NotionRestClient

    async with NotionRestClient(
        target.token.get_secret_value(), transport=transport
    ) as client:
        return (await check_schema(client, target.database_id))[1]


async def _apply(target: NotionTarget, transport) -> "SchemaDiff":
    from job_matching.infrastructure.notion.card_writer import apply_schema
    from job_matching.infrastructure.notion.rest import NotionWriteClient

    async with NotionWriteClient(
        target.token.get_secret_value(), transport=transport
    ) as client:
        return await apply_schema(
            client, target.database_id, confirm=True, add_options=False
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    transport: "httpx2.AsyncBaseTransport | None" = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m job_matching.notion_schema",
        description="Dry-run by default. --apply adds missing properties (DEV only).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="add the missing properties (NOTION_ENV=dev only; needs approval)",
    )
    args = parser.parse_args(argv)

    if env_file is not None:
        load_dotenv(env_file, override=False)
    from job_matching.infrastructure.mcp.errors import BoundaryError
    from job_matching.infrastructure.notion.rest import NotionAPIError

    try:
        settings = NotionSettings()
        target = settings.target()
        if args.apply and (reason := refusal(settings, target)):
            print(f"refused: {reason}", file=sys.stderr)
            return REFUSED
        diff = aio.run(_dry_run(target, transport))
        for line in render(diff, environment=target.environment, mode="dry-run"):
            print(line)
        if not args.apply or diff.wrong_type:
            if diff.wrong_type:
                print("blocked: fix the listed properties by hand; nothing was changed")
            return _status(diff)
        if not diff.missing:
            print("apply: no missing properties; nothing was changed")
            return _status(diff)
        after = aio.run(_apply(target, transport))
    except (JobMatchingError, NotionAPIError, BoundaryError) as e:
        print(f"error: {e}", file=sys.stderr)
        return ERROR
    for line in render(after, environment=target.environment, mode="after apply"):
        print(line)
    return _status(after)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
