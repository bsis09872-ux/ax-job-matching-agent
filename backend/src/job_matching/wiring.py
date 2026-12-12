"""Assemble adapters for the ports. The only module that knows every layer."""

from pathlib import Path

from job_matching.application.ports import (
    EvidenceExplorer,
    PolicyProvider,
    PromptProvider,
)
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.config import Settings
from job_matching.shared.errors import ConfigurationError

# Repository root; Drive credentials are resolved under <root>/secrets.
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def build_policy_provider(settings: Settings) -> PolicyProvider:
    return FilePolicyProvider(settings.policy_dir)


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
