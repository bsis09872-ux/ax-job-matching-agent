"""Assemble adapters for the ports. The only module that knows every layer."""

from pathlib import Path
from typing import TYPE_CHECKING

from job_matching.application.ports import (
    EvidenceExplorer,
    PolicyProvider,
    PromptProvider,
    SalaryReference,
)
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.config import SalaryMCPSettings, Settings
from job_matching.shared.errors import ConfigurationError

if TYPE_CHECKING:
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
