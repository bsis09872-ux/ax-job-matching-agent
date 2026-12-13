from pathlib import Path

import pytest

from job_matching import mcp_servers
from job_matching.shared.errors import ConfigurationError

FIXTURES = Path(__file__).parents[1] / "fixtures" / "policy"
TOKEN = "entry-test-token-" + "y" * 20


@pytest.fixture
def salary_env(monkeypatch):
    monkeypatch.setenv("JOB_MATCHING_POLICY_DIR", str(FIXTURES))
    monkeypatch.setenv("SALARY_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("SALARY_MCP_PORT", "8101")
    monkeypatch.setenv("SALARY_MCP_AUTH_TOKEN", TOKEN)
    monkeypatch.delenv("SALARY_MCP_ALLOWED_HOSTS", raising=False)


def test_salary_server_is_built_and_served_on_the_configured_bind(salary_env):
    calls = []
    code = mcp_servers.main(
        ["salary"], env_file=None, serve=lambda app, **kw: calls.append((app, kw))
    )
    assert code == 0
    assert calls[0][1] == {"host": "127.0.0.1", "port": 8101}


def test_missing_port_stops_start_up_before_serving(salary_env, monkeypatch):
    monkeypatch.delenv("SALARY_MCP_PORT")
    with pytest.raises(ConfigurationError, match="SALARY_MCP_PORT"):
        mcp_servers.main(["salary"], env_file=None, serve=pytest.fail)


def test_env_file_is_loaded_without_overriding_the_process(salary_env, tmp_path):
    env = tmp_path / ".env"
    env.write_text("SALARY_MCP_PORT=9999\n", encoding="utf-8")
    calls = []
    mcp_servers.main(["salary"], env_file=env, serve=lambda app, **kw: calls.append(kw))
    assert calls[0]["port"] == 8101


def test_unknown_server_name_is_rejected():
    with pytest.raises(SystemExit):
        mcp_servers.main(["unknown"], env_file=None, serve=pytest.fail)
