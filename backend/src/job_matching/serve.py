"""Serve the batch API (WBS 5.1) over the real evaluation collaborators.

    uv run --locked python -m job_matching.serve --cards-dir DIR
        --io-retries N --llm-retries N --output-fix-attempts N
        [--backoff-seconds S] [--publisher local|notion] [--api-fallback]

A composition root next to evaluate: it loads <repo>/.env without overriding
the process environment, validates every setting before anything listens,
then serves the FastAPI app (presentation/api) on one uvicorn worker. The
lifespan opens the collaborators exactly as ``evaluate run`` does
(``wiring.open_evaluation_deps``, which fetches the managed prompts first)
and the checkpointer, once, and closes them on shutdown.

Every evaluation started through the API calls Drive, OpenAI, Langfuse and the
salary MCP server for real: run it only with approval. The synthetic server
is ``python -m job_matching.demo.serve``.

Bind: JOB_MATCHING_API_HOST (default 127.0.0.1) and JOB_MATCHING_API_PORT
(default 8000). A non-loopback host must list the Host header values it
accepts in JOB_MATCHING_API_ALLOWED_HOSTS; otherwise start-up stops. The API
has no authentication, so keep it on loopback.

uvicorn runs on the loop ``shared.aio`` picks (a selector loop on Windows), the
same loop the CLI uses, so psycopg's async mode and the KorDoc worker work.
"""

import argparse
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from job_matching import evaluate, wiring
from job_matching.infrastructure.mcp.client import is_loopback
from job_matching.presentation.api.app import LOOPBACK_HOSTS, create_app
from job_matching.presentation.api.service import BatchService
from job_matching.shared import aio
from job_matching.shared.config import ApiServerSettings
from job_matching.shared.errors import ConfigurationError, JobMatchingError

if TYPE_CHECKING:
    from fastapi import FastAPI

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"


def host_allowlist(server: ApiServerSettings) -> list[str]:
    """Host values the app accepts; a non-loopback bind must name them."""
    listed = server.listed_hosts()
    if is_loopback(server.host):
        return list(dict.fromkeys([*LOOPBACK_HOSTS, *listed]))
    if not listed:
        raise ConfigurationError(
            "JOB_MATCHING_API_ALLOWED_HOSTS must list the Host values "
            "a non-loopback JOB_MATCHING_API_HOST accepts"
        )
    return listed


def parser() -> argparse.ArgumentParser:
    """The evaluate run options that shape the graph and the card publisher."""
    p = argparse.ArgumentParser(prog="python -m job_matching.serve")
    evaluate.add_run_options(p)
    return p


def prepare(args: argparse.Namespace) -> evaluate.ProductionRun:
    """Same settings and order as ``evaluate run``; no network request."""
    run = evaluate.prepare_production_run(args)
    if run.checkpoints.checkpointer == "postgres":
        run.checkpoints.require_database_url()  # checked before anything listens
    return run


@asynccontextmanager
async def open_service(run: evaluate.ProductionRun) -> AsyncIterator[BatchService]:
    """Production collaborators and checkpointer for the server's lifetime."""
    async with evaluate.open_production_graph(run) as graph:
        yield BatchService(graph, run.bundle, synthetic=False, tracer=run.tracer)


def run_server(app: "FastAPI", *, host: str, port: int) -> bool:
    """One uvicorn worker on the shared.aio loop. Access logs stay off.

    Returns False when start-up failed (for example the lifespan could not open
    Drive, KorDoc or the checkpointer); uvicorn has logged why.
    """
    import uvicorn

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        log_level="warning",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    aio.run(server.serve())
    return server.started


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = DEFAULT_ENV_FILE,
    serve: Callable[..., bool] = run_server,
) -> int:
    args = parser().parse_args(argv)
    if env_file is not None:
        load_dotenv(env_file, override=False)
    try:
        server = ApiServerSettings()
        hosts = host_allowlist(server)
        prepared = prepare(args)
    except JobMatchingError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if prepared.checkpoints.checkpointer == "memory":
        print(
            "warning: memory checkpointer; batches are lost when the server stops",
            file=sys.stderr,
        )
    app = create_app(lambda: open_service(prepared), allowed_hosts=hosts)
    print(f"serving http://{server.host}:{server.port}/docs", file=sys.stderr)
    return 0 if serve(app, host=server.host, port=server.port) else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
