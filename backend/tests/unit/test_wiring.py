from pathlib import Path

import pytest

from job_matching import wiring
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer
from job_matching.shared.config import (
    NotionMCPSettings,
    NotionSettings,
    SalaryMCPSettings,
    Settings,
)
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


def test_relative_policy_dir_resolves_from_repository_root(monkeypatch, tmp_path):
    relative = FIXTURES.relative_to(wiring.REPOSITORY_ROOT)
    monkeypatch.chdir(tmp_path)  # a different working directory must not matter
    provider = wiring.build_policy_provider(Settings(policy_dir=relative))
    assert provider.load("sample-policy").data["version"] == "fixture-0"
    assert wiring.resolve_from_root(None) is None
    assert wiring.resolve_from_root(FIXTURES) == FIXTURES


def test_salary_reference_needs_url_and_token():
    token = "wiring-token-" + "z" * 20
    url = "http://127.0.0.1:8101/mcp"
    client = wiring.build_salary_reference(SalaryMCPSettings(url=url, auth_token=token))
    assert token not in repr(client)
    with pytest.raises(ConfigurationError, match="SALARY_MCP_URL"):
        wiring.build_salary_reference(SalaryMCPSettings(url="", auth_token=token))
    with pytest.raises(ConfigurationError, match="SALARY_MCP_AUTH_TOKEN"):
        wiring.build_salary_reference(SalaryMCPSettings(url=url, auth_token=" "))


def test_mcp_settings_hide_the_token_and_parse_hosts():
    token = "settings-token-" + "q" * 20
    settings = SalaryMCPSettings(
        auth_token=token, allowed_hosts=" a.example:443, ,b.example "
    )
    assert token not in repr(settings) and token not in str(settings.model_dump())
    assert settings.host_allowlist() == ["a.example:443", "b.example"]
    assert settings.host == "127.0.0.1"


def test_deep_agent_disabled_by_default_and_enabled_needs_adapter(monkeypatch):
    monkeypatch.delenv("JOB_MATCHING_DEEP_AGENT_ENABLED", raising=False)
    explorer = wiring.build_evidence_explorer(Settings())
    assert isinstance(explorer, NullEvidenceExplorer)
    with pytest.raises(ConfigurationError):
        wiring.build_evidence_explorer(Settings(deep_agent_enabled=True))


NOTION_DB = "11111111-2222-3333-4444-555555555555"
NOTION_DEV = "ntn_fake_dev_token_for_tests_only"
NOTION_PROD = "ntn_fake_prod_token_for_tests_only"
NOTION_MCP_TOKEN = "notion-mcp-wiring-token-" + "m" * 16


def notion_settings(**overrides):
    values = {
        "env": "dev",
        "dev_token": NOTION_DEV,
        "dev_database_id": NOTION_DB,
        "prod_token": NOTION_PROD,
        "prod_database_id": NOTION_DB.replace("1", "2"),
    }
    return NotionSettings(**(values | overrides))


def test_notion_env_picks_exactly_one_pair():
    dev = notion_settings().target()
    assert dev.environment == "dev"
    assert dev.token.get_secret_value() == NOTION_DEV
    prod = notion_settings(env="prod").target()
    assert prod.token.get_secret_value() == NOTION_PROD
    assert prod.database_id == NOTION_DB.replace("1", "2")


@pytest.mark.parametrize(
    ("overrides", "variable"),
    [
        ({"env": ""}, "NOTION_ENV"),
        ({"env": "prod", "prod_token": ""}, "NOTION_PROD_TOKEN"),
        ({"env": "prod", "prod_database_id": " "}, "NOTION_PROD_DATABASE_ID"),
        ({"dev_database_id": "not-an-id"}, "NOTION_DEV_DATABASE_ID"),
    ],
)
def test_missing_notion_values_never_fall_back(overrides, variable):
    with pytest.raises(ConfigurationError, match=variable) as caught:
        notion_settings(**overrides).target()
    assert NOTION_DEV not in str(caught.value) and NOTION_PROD not in str(caught.value)


def test_notion_settings_and_target_hide_tokens():
    settings = notion_settings()
    for text in (repr(settings), str(settings.model_dump()), repr(settings.target())):
        assert NOTION_DEV not in text and NOTION_PROD not in text


def test_notion_settings_read_the_environment(monkeypatch):
    monkeypatch.setenv("NOTION_ENV", "prod")
    monkeypatch.setenv("NOTION_PROD_TOKEN", NOTION_PROD)
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", NOTION_DB)
    for key in ("NOTION_DEV_TOKEN", "NOTION_DEV_DATABASE_ID"):
        monkeypatch.delenv(key, raising=False)
    assert NotionSettings().target().environment == "prod"


def test_notion_mcp_app_is_built_without_calling_notion():
    mcp = NotionMCPSettings(port=8102, auth_token=NOTION_MCP_TOKEN)
    app = wiring.build_notion_mcp_app(notion_settings(), mcp)
    assert callable(app)


def test_notion_mcp_token_must_differ_from_the_integration_token():
    mcp = NotionMCPSettings(port=8102, auth_token=NOTION_DEV + "-padding-to-32")
    clash = notion_settings(dev_token=NOTION_DEV + "-padding-to-32")
    with pytest.raises(ConfigurationError, match="must differ") as caught:
        wiring.build_notion_mcp_app(clash, mcp)
    assert NOTION_DEV not in str(caught.value)


def test_notion_workspace_needs_url_and_its_own_token():
    url = "http://127.0.0.1:8102/mcp"
    client = wiring.build_notion_workspace(
        NotionMCPSettings(url=url, auth_token=NOTION_MCP_TOKEN)
    )
    assert NOTION_MCP_TOKEN not in repr(client)
    with pytest.raises(ConfigurationError, match="NOTION_MCP_AUTH_TOKEN"):
        wiring.build_notion_workspace(NotionMCPSettings(url=url, auth_token=""))
