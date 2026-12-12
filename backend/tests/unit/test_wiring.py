from pathlib import Path

import pytest

from job_matching import wiring
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.shared.config import Settings
from job_matching.shared.errors import ConfigurationError, PrivateResourceUnavailable

FIXTURES = Path(__file__).parents[1] / "fixtures" / "policy"


def test_repository_root_contains_secrets_location():
    assert (wiring.REPOSITORY_ROOT / "pyproject.toml").is_file()


def test_settings_read_prefixed_environment(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_POLICY_DIR", str(FIXTURES))
    monkeypatch.setenv("JOB_MATCHING_DEEP_AGENT_ENABLED", "true")
    settings = Settings()
    assert settings.policy_dir == FIXTURES
    assert settings.deep_agent_enabled is True


def test_policy_provider_requires_a_directory(monkeypatch):
    monkeypatch.delenv("JOB_MATCHING_POLICY_DIR", raising=False)
    with pytest.raises(PrivateResourceUnavailable):
        wiring.build_policy_provider(Settings())
    provider = wiring.build_policy_provider(Settings(policy_dir=FIXTURES))
    assert provider.load("sample-policy").data["version"] == "fixture-0"


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_policy_dir_is_unset_not_current_directory(monkeypatch, blank):
    monkeypatch.setenv("JOB_MATCHING_POLICY_DIR", blank)
    assert Settings().policy_dir is None
    with pytest.raises(PrivateResourceUnavailable):
        wiring.build_policy_provider(Settings())


def test_deep_agent_disabled_by_default_and_enabled_needs_adapter(monkeypatch):
    monkeypatch.delenv("JOB_MATCHING_DEEP_AGENT_ENABLED", raising=False)
    explorer = wiring.build_evidence_explorer(Settings())
    assert isinstance(explorer, NullEvidenceExplorer)
    with pytest.raises(ConfigurationError):
        wiring.build_evidence_explorer(Settings(deep_agent_enabled=True))
