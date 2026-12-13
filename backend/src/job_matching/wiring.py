"""Assemble adapters for the ports. The only module that knows every layer."""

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
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.config import (
    CheckpointSettings,
    NotionMCPSettings,
    NotionSettings,
    SalaryMCPSettings,
    Settings,
)
from job_matching.shared.errors import ConfigurationError

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.checkpoint.serde.base import SerializerProtocol
    from starlette.types import ASGIApp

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
    if not settings.deep_agent_enabled:
        return NullEvidenceExplorer()
    raise ConfigurationError(
        "Deep Agent exploration is enabled but no Deep Agents adapter is installed"
    )


def build_prompt_provider(settings: Settings) -> PromptProvider:
    # Imported lazily so offline tooling never constructs a network client.
    from langfuse import Langfuse

    from job_matching.infrastructure.langfuse.prompts import LangfusePromptProvider

    return LangfusePromptProvider(Langfuse(), settings.prompt_label)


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
        create_server(target.token.get_secret_value(), target.database_id),
        token=token,
        host=notion_mcp.host,
        allowed_hosts=notion_mcp.host_allowlist(),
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
