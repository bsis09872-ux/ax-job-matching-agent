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
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from job_matching import evaluate, wiring
from job_matching.application.contracts import CardPublisher
from job_matching.application.graph.runtime import GraphSettings
from job_matching.application.ports import PromptProvider, SalaryReference
from job_matching.application.tracing import RunTracer
from job_matching.application.use_cases.policies import PolicyBundle
from job_matching.infrastructure.mcp.client import is_loopback
from job_matching.presentation.api.app import LOOPBACK_HOSTS, create_app
from job_matching.presentation.api.service import BatchService
from job_matching.shared import aio
from job_matching.shared.config import (
    CheckpointSettings,
    KordocRuntimeSettings,
    LLMSettings,
    PromptNames,
    SalaryMCPSettings,
    Settings,
)
from job_matching.shared.errors import ConfigurationError, JobMatchingError

if TYPE_CHECKING:
    from fastapi import FastAPI

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"


class ApiServerSettings(BaseSettings):
    """Where the API listens: JOB_MATCHING_API_* (proposal: shared/config.py)."""

    model_config = SettingsConfigDict(env_prefix="JOB_MATCHING_API_", extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    # Comma-separated Host header values; required only for a non-loopback bind.
    allowed_hosts: str = ""

    def host_allowlist(self) -> list[str]:
        """Host values the app accepts; a non-loopback bind must name them."""
        listed = [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]
        if is_loopback(self.host):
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
    p.add_argument("--publisher", choices=("local", "notion"), default="local")
    p.add_argument("--cards-dir", type=Path, help="required with --publisher local")
    p.add_argument("--io-retries", type=int)
    p.add_argument("--llm-retries", type=int)
    p.add_argument("--output-fix-attempts", type=int)
    p.add_argument("--backoff-seconds", type=float, default=0.0)
    p.add_argument("--api-fallback", action="store_true")
    return p


@dataclass(frozen=True)
class Prepared:
    """Everything validated before the server listens; nothing opened yet."""

    bundle: PolicyBundle
    checkpoints: CheckpointSettings
    llm: LLMSettings
    graph_settings: GraphSettings
    publisher: CardPublisher
    salary: SalaryReference
    prompts: PromptProvider
    tracer: RunTracer
    api_fallback: bool


def prepare(args: argparse.Namespace) -> Prepared:
    """Same settings and order as ``evaluate run``; no network request."""
    settings = Settings()
    if settings.policy_dir is None:
        raise ConfigurationError("JOB_MATCHING_POLICY_DIR is not set")
    bundle = wiring.build_policy_bundle(settings.policy_dir)
    checkpoints = CheckpointSettings()
    if checkpoints.require_backend() == "postgres":
        checkpoints.require_database_url()  # checked before anything listens
    llm = LLMSettings()
    model_name = llm.require()[1]
    return Prepared(
        bundle=bundle,
        checkpoints=checkpoints,
        llm=llm,
        graph_settings=evaluate.graph_settings(args, model_name),
        publisher=evaluate.build_publisher(args),
        salary=wiring.build_salary_reference(SalaryMCPSettings()),
        prompts=wiring.build_prompt_provider(settings),
        tracer=wiring.build_run_tracer(settings),
        api_fallback=args.api_fallback,
    )


@asynccontextmanager
async def open_service(prepared: Prepared) -> AsyncIterator[BatchService]:
    """Production collaborators and checkpointer for the server's lifetime."""
    async with (
        wiring.open_evaluation_deps(
            publisher=prepared.publisher,
            salary=prepared.salary,
            prompts=prepared.prompts,
            llm=prepared.llm,
            names=PromptNames(),
            kordoc=KordocRuntimeSettings(),
            api_fallback=prepared.api_fallback,
        ) as deps,
        wiring.build_checkpointer(prepared.checkpoints) as saver,
    ):
        graph = wiring.build_graph(deps, prepared.graph_settings, saver)
        yield BatchService(
            graph, prepared.bundle, synthetic=False, tracer=prepared.tracer
        )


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
        hosts = server.host_allowlist()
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
