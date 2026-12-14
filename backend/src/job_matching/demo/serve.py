"""Serve the batch API over the synthetic demo collaborators (no external call).

    uv run --locked python -m job_matching.demo.serve [--checkpointer memory|postgres]
                                                      [--policy-dir DIR]
    uv run --locked python -m job_matching.demo.serve --print-request

LOCAL DEMO ONLY, like ``python -m job_matching.demo``: the real graph, use
cases, checkpointer and API over synthetic applicants; reports carry
``synthetic: true``. ``--print-request`` prints a ``POST /api/batches`` body
with the synthetic applicants the demo documents exist for. Host and port come
from JOB_MATCHING_API_* as for ``python -m job_matching.serve``.
"""

import argparse
import json
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

from job_matching import serve, wiring
from job_matching.demo import DEMO_SETTINGS, demo_deps
from job_matching.demo.__main__ import FIXTURE_POLICIES
from job_matching.demo.applications import demo_batch
from job_matching.presentation.api.app import create_app, local_origins
from job_matching.presentation.api.service import BatchService
from job_matching.shared.config import ApiServerSettings, CheckpointSettings
from job_matching.shared.errors import JobMatchingError


def request_body() -> dict:
    applications, _files = demo_batch()
    return {
        "applications": [
            a.model_dump(exclude={"portfolio_submitted"}) for a in applications
        ]
    }


@asynccontextmanager
async def open_demo_service(
    policy_dir: Path, checkpoints: CheckpointSettings
) -> AsyncIterator[BatchService]:
    bundle = wiring.build_policy_bundle(policy_dir)
    _applications, files = demo_batch()
    async with wiring.build_checkpointer(checkpoints) as saver:
        graph = wiring.build_graph(demo_deps(files), DEMO_SETTINGS, saver)
        yield BatchService(graph, bundle, synthetic=True)


def main(
    argv: Sequence[str] | None = None,
    *,
    env_file: Path | None = serve.DEFAULT_ENV_FILE,
    run: Callable[..., bool] = serve.run_server,
) -> int:
    p = argparse.ArgumentParser(prog="python -m job_matching.demo.serve")
    p.add_argument("--checkpointer", choices=("memory", "postgres"), default="memory")
    p.add_argument("--policy-dir", type=Path, default=FIXTURE_POLICIES)
    p.add_argument("--print-request", action="store_true")
    args = p.parse_args(argv)
    if args.print_request:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(request_body(), ensure_ascii=False, indent=2))
        return 0
    if env_file is not None:
        load_dotenv(env_file, override=False)
    try:
        server = ApiServerSettings()
        hosts = serve.host_allowlist(server)
        checkpoints = CheckpointSettings().model_copy(
            update={"checkpointer": args.checkpointer}
        )
        if checkpoints.require_backend() == "postgres":
            checkpoints.require_database_url()
        wiring.build_policy_bundle(args.policy_dir)  # stop before listening
    except JobMatchingError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    app = create_app(
        lambda: open_demo_service(args.policy_dir, checkpoints),
        allowed_hosts=hosts,
        allowed_origins=local_origins(hosts, server.port),
    )
    print(
        f"serving (synthetic) http://{serve.as_host_header(server.host)}:{server.port}/docs",
        file=sys.stderr,
    )
    return 0 if run(app, host=server.host, port=server.port) else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
