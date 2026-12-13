"""Run a real evaluation batch and print its report as JSON (WBS 7.1 · 7.5).

    uv run python -m job_matching.evaluate run    --applications FILE --cards-dir DIR
                                                  --io-retries N --llm-retries N
                                                  --output-fix-attempts N
                                                  [--batch-id ID] [--out FILE]
    uv run python -m job_matching.evaluate resume --batch-id ID  (same options as run,
                                                  without --applications)
    uv run python -m job_matching.evaluate show   --batch-id ID  [--out FILE]

The real path: Drive (MCP first) → KorDoc → rule-based masking → OpenAI
extraction, evaluators, reviewer, questions (Langfuse prompts) → salary MCP →
cards in a local folder. Every external call is real, so run it only with
approval. It never writes to Notion and never uses the demo stand-ins
(python -m job_matching.demo is the synthetic path).

Settings come from the environment (<repo>/.env is loaded without overriding the
process): JOB_MATCHING_POLICY_DIR, JOB_MATCHING_CHECKPOINTER (+ DATABASE_URL),
JOB_MATCHING_LLM_*, OPENAI_API_KEY, JOB_MATCHING_PROMPT_*, JOB_MATCHING_KORDOC_*,
GOOGLE_*, SALARY_MCP_*, LANGFUSE_*. Retry counts have no default yet
(architecture guide §7), so run and resume take them as options.

The applications file (YAML or JSON) lists who is in the batch. It holds names,
so keep it, the cards folder and the report out of every repository:

    applications:
      - {id: A01, name: ..., track: 경력, resume_ref: <Drive file ID>,
         portfolio_ref: <Drive file ID or null>}
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import TypeAdapter, ValidationError

from job_matching import wiring
from job_matching.application.cards.publishing import CardPublishingService
from job_matching.application.contracts import CardPublisher
from job_matching.application.graph.runtime import GraphDeps, GraphSettings, Retry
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
from job_matching.domain.state import Application
from job_matching.infrastructure.cards.local_files import LocalFileCardGateway
from job_matching.infrastructure.drive.google_drive import (
    AuthenticationRequired,
    DriveError,
)
from job_matching.infrastructure.parsers.kordoc_parser import ParserError
from job_matching.shared import aio
from job_matching.shared.config import (
    CheckpointSettings,
    KordocRuntimeSettings,
    LLMSettings,
    NotionMCPSettings,
    PromptNames,
    SalaryMCPSettings,
    Settings,
)
from job_matching.shared.errors import ConfigurationError, JobMatchingError

DEFAULT_ENV_FILE = wiring.REPOSITORY_ROOT / ".env"
_APPLICATIONS = TypeAdapter(list[Application])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m job_matching.evaluate")
    parser.add_argument("command", choices=("run", "resume", "show"))
    parser.add_argument("--batch-id")
    parser.add_argument("--applications", type=Path)
    parser.add_argument(
        "--publisher",
        choices=("local", "notion"),
        default="local",
        help="local: --cards-dir folder; notion: the Notion MCP server's card tools",
    )
    parser.add_argument(
        "--cards-dir", type=Path, help="required with --publisher local"
    )
    parser.add_argument("--io-retries", type=int)
    parser.add_argument("--llm-retries", type=int)
    parser.add_argument("--output-fix-attempts", type=int)
    parser.add_argument("--backoff-seconds", type=float, default=0.0)
    parser.add_argument(
        "--api-fallback",
        action="store_true",
        help="read files the signed-in account does not own through the Drive API",
    )
    parser.add_argument("--out", type=Path)
    return parser


def load_applications(path: Path) -> list[Application]:
    """The batch's applications. Errors name the field, never the value."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ConfigurationError(
            f"applications file unreadable ({type(e).__name__})"
        ) from None
    items = raw.get("applications") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        raise ConfigurationError(
            "applications file needs a non-empty 'applications' list"
        )
    try:
        applications = _APPLICATIONS.validate_python(items)
    except ValidationError as e:
        where = sorted({".".join(map(str, err["loc"])) for err in e.errors()})
        raise ConfigurationError(f"invalid applications: {', '.join(where)}") from None
    ids = [a.id for a in applications]
    if len(ids) != len(set(ids)):
        raise ConfigurationError("application ids must be unique")
    return applications


def graph_settings(args: argparse.Namespace, model_name: str) -> GraphSettings:
    missing = [
        flag
        for flag, value in [
            ("--io-retries", args.io_retries),
            ("--llm-retries", args.llm_retries),
            ("--output-fix-attempts", args.output_fix_attempts),
        ]
        if value is None
    ]
    if missing:
        raise ConfigurationError(f"{', '.join(missing)} required (no default yet)")
    return GraphSettings(
        io_retry=Retry(args.io_retries, args.backoff_seconds),
        llm_retry=Retry(args.llm_retries, args.backoff_seconds),
        output_fix_attempts=args.output_fix_attempts,
        model_name=model_name,
    )


def build_publisher(args: argparse.Namespace) -> CardPublisher:
    """Local folder by default; Notion only when asked for (server-side writes
    stay off unless NOTION_MCP_CARD_WRITES=true, PROD also needs its own lock)."""
    if args.publisher == "notion":
        return wiring.build_card_publisher(NotionMCPSettings())
    if args.cards_dir is None:
        raise ConfigurationError("--cards-dir required with --publisher local")
    return CardPublishingService(LocalFileCardGateway(args.cards_dir))


class _NotForReading:
    """Collaborator for `show`: the graph is only read, so any call is a bug."""

    def __getattr__(self, name: str) -> Any:
        raise RuntimeError("show reads the checkpoint only")


def _reader_deps() -> GraphDeps:
    x = _NotForReading()
    return GraphDeps(
        documents=x,
        parser=x,
        masker=x,
        extractor=x,
        evaluators={"Tech Lead": x, "HR Agent": x},
        reviewer=x,
        salary=x,
        questions=x,
        publisher=x,
    )


async def _execute(args: argparse.Namespace) -> BatchReport | None:
    settings = Settings()
    if settings.policy_dir is None:
        raise ConfigurationError("JOB_MATCHING_POLICY_DIR is not set")
    bundle = wiring.build_policy_bundle(settings.policy_dir)
    checkpoints = CheckpointSettings()
    checkpoints.require_backend()

    if args.command == "show":
        async with wiring.build_checkpointer(checkpoints) as saver:
            graph = wiring.build_graph(_reader_deps(), _show_settings(), saver)
            return await report_batch(graph, bundle, args.batch_id, synthetic=False)

    applications = (
        load_applications(args.applications) if args.command == "run" else None
    )
    llm = LLMSettings()
    model_name = llm.require()[1]
    settings_ = graph_settings(args, model_name)
    publisher = build_publisher(args)
    tracer = wiring.build_run_tracer(settings)
    async with (
        wiring.open_evaluation_deps(
            publisher=publisher,
            salary=wiring.build_salary_reference(SalaryMCPSettings()),
            prompts=wiring.build_prompt_provider(settings),
            llm=llm,
            names=PromptNames(),
            kordoc=KordocRuntimeSettings(),
            api_fallback=args.api_fallback,
            deep_agent_enabled=settings.deep_agent_enabled,
        ) as deps,
        wiring.build_checkpointer(checkpoints) as saver,
    ):
        graph = wiring.build_graph(deps, settings_, saver)
        if args.command == "run":
            state = await start_batch(
                graph, bundle, args.batch_id, applications, tracer=tracer
            )
        else:
            state = await resume_batch(graph, bundle, args.batch_id, tracer=tracer)
    return build_batch_report(state, synthetic=False)


def _show_settings() -> GraphSettings:
    # Reading a checkpoint runs no node, so the retry values are never used.
    return GraphSettings(Retry(1), Retry(1), output_fix_attempts=0, model_name="-")


def _emit(text: str, out: Path | None) -> None:
    if out is None:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    else:
        out.write_text(text + "\n", encoding="utf-8")
        print(f"report written: {out}", file=sys.stderr)


def main(
    argv: Sequence[str] | None = None, *, env_file: Path | None = DEFAULT_ENV_FILE
) -> int:
    args = _parser().parse_args(argv)
    if args.command == "run":
        if args.applications is None:
            print("error: --applications is required", file=sys.stderr)
            return 2
        args.batch_id = args.batch_id or datetime.now(UTC).strftime("eval-%Y%m%d%H%M%S")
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
    except (AuthenticationRequired, DriveError, ParserError) as e:
        # Fixed messages only: adapters never put tokens or document text in them.
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if report is None:
        print(f"error: batch {args.batch_id} does not exist", file=sys.stderr)
        return 1
    _emit(report.model_dump_json(indent=2), args.out)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
