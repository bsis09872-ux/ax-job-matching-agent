"""Compare the Notion card database with the card design and add what is missing.

    uv run python -m job_matching.notion_schema            # dry-run (default)
    uv run python -m job_matching.notion_schema --apply    # DEV, after approval

A composition root like checkpoints: it loads <repo>/.env without overriding the
process environment and reads the NOTION_ENV pair (shared.config.NotionSettings).
The dry-run only reads and runs on DEV and PROD. ``--apply`` adds missing
properties and missing select options and nothing else: it never deletes,
renames or retypes a property or an option. A wrong type stays blocked; a type
change (e.g. rich_text → url) is a separate migration. ``--apply`` runs on DEV;
on PROD it is refused before any Notion client is built unless
NOTION_PROD_WRITES_ENABLED=true (separate approval; the command line has no
flag for it). Output carries the environment name, property names,
types and options only, never a token, an ID or a page value.

Exit codes: 0 schema matches the design · 1 error · 2 changes pending (dry-run)
· 3 refused or blocked (PROD locked, wrong type).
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

OK, ERROR, PENDING, REFUSED = 0, 1, 2, 3


def _same_id(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return a.strip().lower().replace("-", "") == b.strip().lower().replace("-", "")


def refusal(
    settings: NotionSettings, target: NotionTarget, *, prod_writes_enabled: bool
) -> str | None:
    """Why ``--apply`` may not run against this target, or None if it may."""
    if target.environment == "prod":
        if prod_writes_enabled is True:
            return None
        return "PROD writes are locked; --apply runs with NOTION_ENV=dev"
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
    counts = {a: sum(i.action == a for i in items) for a in ("add", "blocked")}
    lines.append(f"summary: add {counts['add']} · blocked {counts['blocked']}")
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


async def _apply(
    target: NotionTarget, transport, *, prod_writes_enabled: bool
) -> "SchemaDiff":
    from job_matching.infrastructure.notion.card_writer import apply_schema
    from job_matching.infrastructure.notion.rest import NotionWriteClient

    async with NotionWriteClient(
        target.token.get_secret_value(), transport=transport
    ) as client:
        return await apply_schema(
            client,
            target.database_id,
            confirm=True,
            environment=target.environment,
            prod_writes_enabled=prod_writes_enabled,
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    transport: "httpx2.AsyncBaseTransport | None" = None,
    prod_writes_enabled: bool = False,
) -> int:
    """``prod_writes_enabled`` comes from the composition root only (no flag)."""
    parser = argparse.ArgumentParser(
        prog="python -m job_matching.notion_schema",
        description="Dry-run by default. --apply adds missing properties and "
        "options (DEV).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="add missing properties and options (NOTION_ENV=dev; needs approval)",
    )
    args = parser.parse_args(argv)
    # Property names are Korean; a Windows console defaults to cp949.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    if env_file is not None:
        load_dotenv(env_file, override=False)
    from job_matching.infrastructure.mcp.errors import BoundaryError
    from job_matching.infrastructure.notion.rest import NotionAPIError

    try:
        settings = NotionSettings()
        target = settings.target()
        prod_writes_enabled = prod_writes_enabled or settings.prod_writes_enabled
        reason = args.apply and refusal(
            settings, target, prod_writes_enabled=prod_writes_enabled
        )
        if reason:
            print(f"refused: {reason}", file=sys.stderr)
            return REFUSED
        diff = aio.run(_dry_run(target, transport))
        for line in render(diff, environment=target.environment, mode="dry-run"):
            print(line)
        if not args.apply or diff.wrong_type:
            if diff.wrong_type:
                print("blocked: fix the listed properties by hand; nothing was changed")
            return _status(diff)
        if diff.ok:
            print("apply: nothing to add; nothing was changed")
            return _status(diff)
        after = aio.run(
            _apply(target, transport, prod_writes_enabled=prod_writes_enabled)
        )
    except (JobMatchingError, NotionAPIError, BoundaryError) as e:
        print(f"error: {e}", file=sys.stderr)
        return ERROR
    for line in render(after, environment=target.environment, mode="after apply"):
        print(line)
    return _status(after)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
