"""Assemble adapters for the ports. The only module that knows every layer."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from job_matching.application.ports import (
    EvidenceExplorer,
    NotionWorkspace,
    PolicyProvider,
    PromptProvider,
    SalaryReference,
)
from job_matching.application.tracing import NO_TRACING, RunTracer
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.config import (
    CheckpointSettings,
    KordocRuntimeSettings,
    LLMSettings,
    NotionMCPSettings,
    NotionSettings,
    PromptNames,
    SalaryMCPSettings,
    Settings,
)
from job_matching.shared.errors import ConfigurationError, PromptUnavailable

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.checkpoint.serde.base import SerializerProtocol
    from langgraph.graph.state import CompiledStateGraph
    from starlette.types import ASGIApp

    from job_matching.application.contracts import CardPublisher, DocumentSource
    from job_matching.application.evidence_exploration import (
        ExplorationSettings,
        MaskedDocuments,
    )
    from job_matching.application.graph.exploration import (
        FactClassifier,
        GraphExploration,
    )
    from job_matching.application.graph.runtime import GraphDeps, GraphSettings
    from job_matching.application.use_cases.policies import PolicyBundle
    from job_matching.infrastructure.deep_agents.explorer import AgentFactory
    from job_matching.infrastructure.drive.google_drive_mcp import Approver
    from job_matching.infrastructure.parsers.kordoc_parser import KordocParser

# Repository root; Drive credentials are resolved under <root>/secrets.
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]

SALARY_POLICY = "salary-band"


def resolve_from_root(path: Path | None) -> Path | None:
    """Relative paths in settings mean the repository root, not the process cwd."""
    if path is None or path.is_absolute():
        return path
    return REPOSITORY_ROOT / path


def build_policy_provider(settings: Settings) -> PolicyProvider:
    return FilePolicyProvider(resolve_from_root(settings.policy_dir))


def build_evidence_explorer(settings: Settings) -> EvidenceExplorer:
    """The stand-alone explorer port: Null when disabled. An enabled run connects
    exploration to the graph through build_graph_exploration instead."""
    if not settings.deep_agent_enabled:
        return NullEvidenceExplorer()
    raise ConfigurationError(
        "Deep Agent exploration is enabled: it is connected through "
        "build_graph_exploration, not a stand-alone explorer"
    )


def build_graph_exploration(
    *,
    names: PromptNames,
    prompts: PromptProvider,
    model: "BaseChatModel",
    exploration_settings: "ExplorationSettings | None" = None,
    classify: "FactClassifier | None" = None,
    agent_factory: "AgentFactory | None" = None,
) -> "GraphExploration":
    """GraphDeps.exploration for a run with JOB_MATCHING_DEEP_AGENT_ENABLED=true.

    Every undecided piece must be given: the exploration settings (call
    conditions, eligible criteria, limits, budget, timeout), the fact
    classifier (fact kind and criterion links of explored evidence), the
    explorer prompt name and the Deep Agents SDK (the deep-agents extra) unless
    an agent factory is given. Anything missing raises ConfigurationError that
    names all of it; nothing falls back. Building sends no request.

    The explorer is built per applicant over that applicant's masked documents.
    """
    from job_matching.application.graph.exploration import GraphExploration
    from job_matching.infrastructure.deep_agents.explorer import (
        DeepAgentEvidenceExplorer,
    )
    from job_matching.infrastructure.deep_agents.sdk import deep_agent_factory

    missing: list[str] = []
    if exploration_settings is None:
        missing.append(
            "exploration settings (call conditions, limits, budget, timeout; "
            "no agreed policy source yet)"
        )
    if classify is None:
        missing.append(
            "fact classifier (fact kind and criterion links of explored "
            "evidence; not agreed yet)"
        )
    if not names.explorer:
        missing.append("JOB_MATCHING_PROMPT_EXPLORER")
    factory = agent_factory
    if factory is None:
        try:
            factory = deep_agent_factory(model)
        except RuntimeError:
            missing.append("deep-agents extra (uv sync --extra deep-agents)")
    if missing:
        raise ConfigurationError(
            "JOB_MATCHING_DEEP_AGENT_ENABLED is true but Deep Agent exploration "
            f"is missing: {'; '.join(missing)}"
        )
    prompt_name = names.explorer

    def explorer_for(documents: "MaskedDocuments") -> EvidenceExplorer:
        return DeepAgentEvidenceExplorer(
            documents=documents,
            prompts=prompts,
            prompt_name=prompt_name,
            agent_factory=factory,
        )

    return GraphExploration(exploration_settings, explorer_for, classify)


def build_prompt_provider(settings: Settings) -> PromptProvider:
    # Imported lazily so offline tooling never constructs a network client.
    from job_matching.infrastructure.langfuse.prompts import LangfusePromptProvider

    return LangfusePromptProvider(_langfuse_client(settings), settings.prompt_label)


def _langfuse_client(settings: Settings):
    """Every Langfuse client of the process, built with the privacy hooks.

    The SDK shares resources per public key and the first client decides them,
    so prompts and tracing must both come from here.
    """
    from job_matching.infrastructure.langfuse.client import private_langfuse_client

    return private_langfuse_client(tracing=settings.tracing_enabled)


def build_run_tracer(settings: Settings) -> RunTracer:
    """Langfuse run tracing when JOB_MATCHING_TRACING_ENABLED is true, else none.

    Building sends nothing. Missing credentials, media upload left on
    (LANGFUSE_MEDIA_UPLOAD_ENABLED must be false) or a client built without the
    privacy hooks stop start-up instead of tracing unguarded.
    """
    if not settings.tracing_enabled:
        return NO_TRACING
    from job_matching.infrastructure.langfuse.client import langfuse_run_tracer

    return langfuse_run_tracer(_langfuse_client(settings))


async def require_prompts(
    names: PromptNames, prompts: PromptProvider, *, explorer: bool = False
) -> None:
    """Fetch every managed prompt once before any document is opened.

    A prompt that is not registered (the extraction prompt is still being
    written) stops the run with the variable that names it, instead of each
    applicant ending with a system issue. Nothing is created or registered.
    The explorer prompt is fetched only when exploration is connected.
    """
    required = names.require()
    if explorer:
        required["explorer"] = names.require_explorer()
    for field, name in required.items():
        try:
            await asyncio.to_thread(prompts.get, name)
        except PromptUnavailable:
            raise PromptUnavailable(
                f"JOB_MATCHING_PROMPT_{field.upper()}: prompt not available "
                "for the configured label (register it in Langfuse first)"
            ) from None


def build_salary_reference(salary: SalaryMCPSettings) -> SalaryReference:
    from job_matching.infrastructure.salary_mcp.client import SalaryMCPClient

    return SalaryMCPClient(salary.require_url(), salary.require_token())


def build_salary_mcp_app(settings: Settings, salary: SalaryMCPSettings) -> "ASGIApp":
    """Validate the salary policy, then build the authenticated server app.

    Policy problems stop start-up here; the server never runs on defaults.
    """
    from job_matching.application.use_cases.policies import load_policy
    from job_matching.domain.salary_band import SalaryBandPolicy
    from job_matching.infrastructure.mcp.server import http_app
    from job_matching.infrastructure.salary_mcp.server import create_server

    token = salary.require_token()
    policy = load_policy(
        build_policy_provider(settings), SALARY_POLICY, SalaryBandPolicy
    )
    return http_app(
        create_server(policy.value),
        token=token,
        host=salary.host,
        allowed_hosts=salary.host_allowlist(),
    )


def build_notion_workspace(notion_mcp: NotionMCPSettings) -> NotionWorkspace:
    from job_matching.infrastructure.notion.client import NotionMCPClient

    return NotionMCPClient(notion_mcp.require_url(), notion_mcp.require_token())


def build_notion_mcp_app(
    notion: NotionSettings, notion_mcp: NotionMCPSettings
) -> "ASGIApp":
    """Build the authenticated Notion MCP app for the environment NOTION_ENV picks.

    Only the chosen integration token reaches the server; the other is never read.
    Building makes no Notion request.
    """
    from job_matching.infrastructure.mcp.server import http_app
    from job_matching.infrastructure.notion.server import create_server

    token = notion_mcp.require_token()
    target = notion.target()
    if token == target.token.get_secret_value():
        raise ConfigurationError(
            "NOTION_MCP_AUTH_TOKEN must differ from the Notion integration token"
        )
    return http_app(
        create_server(
            target.token.get_secret_value(),
            target.database_id,
            card_writes=notion_mcp.card_writes,
            environment=target.environment,
            prod_writes_enabled=notion.prod_writes_enabled,
        ),
        token=token,
        host=notion_mcp.host,
        allowed_hosts=notion_mcp.host_allowlist(),
    )


def build_card_publisher(notion_mcp: NotionMCPSettings) -> "CardPublisher":
    """CardPublisher on the Notion MCP server's card tools. No request on build.

    The client knows only the MCP URL and its bearer token; the Notion token,
    database, environment, PROD lock and schema check stay in the server, which
    registers the write tools only with NOTION_MCP_CARD_WRITES=true.
    """
    from job_matching.application.cards.publishing import CardPublishingService
    from job_matching.infrastructure.notion.card_gateway import NotionMCPCardGateway

    return CardPublishingService(
        NotionMCPCardGateway(notion_mcp.require_url(), notion_mcp.require_token())
    )


def build_checkpoint_serde() -> "SerializerProtocol":
    """Serializer that restores only the State types the graph declares."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    from job_matching.application.graph.state import CHECKPOINT_TYPES

    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


@asynccontextmanager
async def build_checkpointer(
    checkpoints: CheckpointSettings,
) -> AsyncIterator["BaseCheckpointSaver"]:
    """Yield the checkpointer JOB_MATCHING_CHECKPOINTER names, for the app's lifetime.

    There is no fallback: postgres without a usable DATABASE_URL, an unreachable
    database or missing tables stop start-up instead of switching to memory.
    Settings are validated before any connection is attempted.
    """
    backend = checkpoints.require_backend()
    serde = build_checkpoint_serde()
    if backend == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        yield InMemorySaver(serde=serde)
        return

    from job_matching.infrastructure.checkpoint.postgres import postgres_checkpointer

    async with postgres_checkpointer(
        checkpoints.require_database_url(),
        min_size=checkpoints.pool_min_size,
        max_size=checkpoints.pool_max_size,
        timeout=checkpoints.pool_timeout,
        serde=serde,
    ) as saver:
        yield saver


def build_policy_bundle(policy_dir: Path) -> "PolicyBundle":
    """Load and validate the four batch policies from one folder (no defaults)."""
    from job_matching.application.use_cases.policies import load_policies

    return load_policies(FilePolicyProvider(resolve_from_root(policy_dir)))


def build_graph(
    deps: "GraphDeps",
    graph_settings: "GraphSettings",
    checkpointer: "BaseCheckpointSaver",
) -> "CompiledStateGraph":
    """The batch graph over the given collaborators, compiled with the checkpointer.

    Collaborators arrive assembled: each field of GraphDeps is either a real
    adapter or, for the local demo, a stand-in (job_matching.demo).
    """
    from job_matching.application.graph.batch import build_batch_graph

    return build_batch_graph(deps, graph_settings, checkpointer=checkpointer)


@asynccontextmanager
async def open_drive_document_source(
    *, api_fallback: bool, approver: "Approver | None" = None
) -> AsyncIterator["DocumentSource"]:
    """The Drive DocumentSource (MCP first) for the folder in GOOGLE_DRIVE_FOLDER_ID.

    Uses the stored OAuth token without a browser; a missing or expired token
    raises AuthenticationRequired (run drive_auth login). Approval requests are
    declined unless an approver is given.
    """
    from job_matching.infrastructure.drive.google_drive import (
        DriveSettings,
        authenticate,
        create_drive_service,
    )
    from job_matching.infrastructure.drive.google_drive_mcp import (
        DriveMCP,
        deny_all,
        open_mcp_session,
    )
    from job_matching.infrastructure.drive.source import DriveDocumentSource

    drive = DriveSettings.from_env(REPOSITORY_ROOT)
    credentials = authenticate(
        drive.client_file, drive.token_file, project_id=drive.project_id
    )
    service = create_drive_service(credentials)
    async with open_mcp_session(
        credentials, drive.mcp_url, approver=approver or deny_all
    ) as connection:
        mcp = DriveMCP(connection, service, drive.folder_id)
        await mcp.discover()
        yield DriveDocumentSource(
            mcp, service, drive.folder_id, api_fallback=api_fallback
        )


def build_chat_model(llm: LLMSettings) -> "BaseChatModel":
    """The chat model shared by the judges, the reviewer and the question drafter.

    Builds the client only; no request is sent until the graph asks.
    """
    from job_matching.infrastructure.llm.openai_chat import build_openai_chat_model

    _provider, model, effort, api_key = llm.require()  # provider: openai only
    return build_openai_chat_model(
        model=model,
        reasoning_effort=effort,
        api_key=api_key,
        timeout_seconds=llm.timeout_seconds,
    )


def build_kordoc_parser(kordoc: KordocRuntimeSettings) -> "KordocParser":
    """KorDoc DocumentParser: Markdown, OCR off unless the environment says otherwise."""
    from job_matching.infrastructure.parsers.kordoc_parser import (
        KordocParser,
        KordocSettings,
    )

    node, cli, timeout = kordoc.require()
    return KordocParser(
        KordocSettings(
            node=resolve_from_root(node),
            cli=resolve_from_root(cli),
            output=kordoc.output,
            timeout_seconds=timeout,
            max_workers=kordoc.max_workers,
            ocr=kordoc.ocr,
        )
    )


def build_model_collaborators(
    names: PromptNames, prompts: PromptProvider, model: "BaseChatModel"
) -> dict:
    """GraphDeps fields served by the model: extractor, evaluators, reviewer, questions."""
    from job_matching.application.evidence import FactExtractor
    from job_matching.application.graph.judges import Judge, Reviewer
    from job_matching.application.graph.questions import QuestionDrafter

    n = names.require()
    return {
        "extractor": FactExtractor(n["extraction"], prompts, model),
        "evaluators": {
            "Tech Lead": Judge("Tech Lead", n["tech_lead"], prompts, model),
            "HR Agent": Judge("HR Agent", n["hr_agent"], prompts, model),
        },
        "reviewer": Reviewer(n["screening"], n["chair"], prompts, model),
        "questions": QuestionDrafter(n["questions"], prompts, model),
    }


@asynccontextmanager
async def open_evaluation_deps(
    *,
    publisher: "CardPublisher",
    salary: SalaryReference,
    prompts: PromptProvider,
    llm: LLMSettings,
    names: PromptNames,
    kordoc: KordocRuntimeSettings,
    api_fallback: bool,
    approver: "Approver | None" = None,
    deep_agent_enabled: bool = False,
) -> AsyncIterator["GraphDeps"]:
    """Production GraphDeps: Drive (MCP first) → KorDoc → rule-based masking →
    model extraction, evaluators, reviewer and questions; salary as given.

    The card publisher is the caller's choice (a local folder until Notion
    writes are approved), so a run never writes to Notion by default. Nothing
    falls back to a demo stand-in. Settings are checked before Drive or KorDoc
    is opened.

    Deep Agent exploration stays disconnected unless ``deep_agent_enabled``
    (JOB_MATCHING_DEEP_AGENT_ENABLED). Its settings and fact classifier have no
    agreed source yet, so an enabled run stops here with a ConfigurationError
    naming what is missing instead of running without them.
    """
    from job_matching.application.graph.runtime import GraphDeps
    from job_matching.infrastructure.privacy.rule_masker import RuleBasedMasker

    model = build_chat_model(llm) if deep_agent_enabled else None
    exploration = (
        build_graph_exploration(names=names, prompts=prompts, model=model)
        if deep_agent_enabled
        else None
    )
    await require_prompts(names, prompts, explorer=exploration is not None)
    model_fields = build_model_collaborators(
        names, prompts, model or build_chat_model(llm)
    )
    parser = build_kordoc_parser(kordoc)
    async with (
        open_drive_document_source(
            api_fallback=api_fallback, approver=approver
        ) as documents,
        parser,
    ):
        yield GraphDeps(
            documents=documents,
            parser=parser,
            masker=RuleBasedMasker(),
            salary=salary,
            publisher=publisher,
            exploration=exploration,
            **model_fields,
        )
