"""Run the local demo batch and print its report as JSON.

    uv run python -m job_matching.demo run    [--batch-id ID] [--out FILE]
    uv run python -m job_matching.demo resume  --batch-id ID  [--out FILE]
    uv run python -m job_matching.demo show    --batch-id ID  [--out FILE]
    uv run python -m job_matching.demo schema                 [--out FILE]

Common options:
    --checkpointer memory|postgres   default memory (postgres uses DATABASE_URL and
                                     keeps the thread for resume/show)
    --policy-dir DIR                 default: the public fake policies in
                                     backend/tests/fixtures/policy
    --salary demo|mcp                default demo; mcp uses the running Salary MCP
                                     server (SALARY_MCP_URL / SALARY_MCP_AUTH_TOKEN)

Loads <repo>/.env without overriding the process environment. The report is
synthetic; do not commit output produced with a private policy folder.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from job_matching import wiring
from job_matching.application.use_cases.batch import (
    BatchError,
    resume_batch,
    start_batch,
)
from job_matching.application.use_cases.batch_report import (
    BatchReport,
    build_batch_report,
    report_batch,
)
from job_matching.demo import DEMO_SETTINGS, demo_deps
from job_matching.demo.applications import demo_batch
from job_matching.shared import aio
from job_matching.shared.config import CheckpointSettings, SalaryMCPSettings
from job_matching.shared.errors import JobMatchingError

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"
FIXTURE_POLICIES = Path("backend/tests/fixtures/policy")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m job_matching.demo")
    parser.add_argument("command", choices=("run", "resume", "show", "schema"))
    parser.add_argument("--batch-id")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--checkpointer", choices=("memory", "postgres"), default="memory"
    )
    parser.add_argument("--policy-dir", type=Path, default=FIXTURE_POLICIES)
    parser.add_argument("--salary", choices=("demo", "mcp"), default="demo")
    return parser


def _emit(text: str, out: Path | None) -> None:
    if out is None:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    else:
        out.write_text(text + "\n", encoding="utf-8")
        print(f"report written: {out}", file=sys.stderr)


async def _execute(args: argparse.Namespace) -> BatchReport | None:
    bundle = wiring.build_policy_bundle(args.policy_dir)
    applications, files = demo_batch()
    real = {}
    if args.salary == "mcp":
        real["salary"] = wiring.build_salary_reference(SalaryMCPSettings())
    deps = demo_deps(files, **real)
    checkpoints = CheckpointSettings().model_copy(
        update={"checkpointer": args.checkpointer}
    )
    async with wiring.build_checkpointer(checkpoints) as saver:
        graph = wiring.build_graph(deps, DEMO_SETTINGS, saver)
        if args.command == "run":
            state = await start_batch(graph, bundle, args.batch_id, applications)
        elif args.command == "resume":
            state = await resume_batch(graph, bundle, args.batch_id)
        else:
            return await report_batch(graph, bundle, args.batch_id, synthetic=True)
        return build_batch_report(state, synthetic=True)


def main(
    argv: Sequence[str] | None = None, *, env_file: Path | None = DEFAULT_ENV_FILE
) -> int:
    args = _parser().parse_args(argv)
    if args.command == "schema":
        import json

        _emit(
            json.dumps(BatchReport.model_json_schema(), ensure_ascii=False, indent=2),
            args.out,
        )
        return 0
    if args.command == "run" and not args.batch_id:
        args.batch_id = datetime.now(UTC).strftime("demo-%Y%m%d%H%M%S")
    if not args.batch_id:
        print("error: --batch-id is required", file=sys.stderr)
        return 2
    if env_file is not None:
        load_dotenv(env_file, override=False)
    try:
        report = aio.run(_execute(args))
    except (BatchError, JobMatchingError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if report is None:
        print(f"error: batch {args.batch_id} does not exist", file=sys.stderr)
        return 1
    _emit(report.model_dump_json(indent=2), args.out)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
