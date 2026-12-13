"""Run this project's own MCP servers over Streamable HTTP.

    uv run python -m job_matching.mcp_servers salary
    uv run python -m job_matching.mcp_servers notion

This is a composition root next to wiring: it loads <repo>/.env without
overriding the process environment, builds the app through wiring and serves it.
Configuration and policy errors stop start-up before anything listens.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.shared.config import (
    NotionMCPSettings,
    NotionSettings,
    SalaryMCPSettings,
    Settings,
)

SERVERS = ("salary", "notion")
DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"


def build(name: str) -> tuple[object, str, int]:
    """Return (app, host, port) for a server name, validating all settings."""
    if name == "salary":
        salary = SalaryMCPSettings()
        port = salary.require_port()
        return wiring.build_salary_mcp_app(Settings(), salary), salary.host, port
    if name == "notion":
        notion_mcp = NotionMCPSettings()
        port = notion_mcp.require_port()
        app = wiring.build_notion_mcp_app(NotionSettings(), notion_mcp)
        return app, notion_mcp.host, port
    raise ValueError(f"Unknown MCP server {name!r}")


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    serve: Callable[..., None] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m job_matching.mcp_servers")
    parser.add_argument("server", choices=SERVERS)
    args = parser.parse_args(argv)

    if env_file is not None:
        load_dotenv(env_file, override=False)
    app, host, port = build(args.server)

    if serve is None:  # pragma: no cover - starts a real listener
        from job_matching.infrastructure.mcp.server import serve
    serve(app, host=host, port=port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
