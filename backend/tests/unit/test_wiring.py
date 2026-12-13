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


def _exploration_pieces():
    from job_matching.application.deep_agent import ExplorationBudget
    from job_matching.application.evidence_exploration import ExplorationSettings
    from job_matching.application.graph.exploration import FactLabel

    settings = ExplorationSettings(  # synthetic test values, not policy
        eligible_criteria=frozenset({"C2"}),
        triggers=frozenset({"사실 충돌"}),
        max_linked_facts=1,
        max_calls_per_applicant=1,
        max_calls_per_batch=1,
        max_batch_tokens=10,
        call_timeout_seconds=1.0,
        budget=ExplorationBudget(
            max_steps=1,
            timeout_seconds=1.0,
            max_tokens=10,
            allowed_tools=frozenset({"read_document"}),
        ),
    )
    return settings, lambda case, item: FactLabel(kind="기술", links=("C2",))


def test_enabled_exploration_names_every_missing_piece(monkeypatch):
    import sys

    from job_matching.shared.config import PromptNames

    monkeypatch.setitem(sys.modules, "deepagents", None)  # extra not installed
    with pytest.raises(ConfigurationError) as e:
        wiring.build_graph_exploration(
            names=PromptNames(), prompts=object(), model=object()
        )
    message = str(e.value)
    assert "JOB_MATCHING_DEEP_AGENT_ENABLED" in message
    for piece in (
        "exploration settings",
        "fact classifier",
        "JOB_MATCHING_PROMPT_EXPLORER",
        "deep-agents extra",
    ):
        assert piece in message


@pytest.mark.parametrize("missing", ["settings", "classify", "prompt", "extra"])
def test_enabled_exploration_never_runs_without_one_piece(monkeypatch, missing):
    import sys

    from job_matching.shared.config import PromptNames

    settings, classify = _exploration_pieces()
    factory = None if missing == "extra" else (lambda spec: None)
    if missing == "extra":
        monkeypatch.setitem(sys.modules, "deepagents", None)
    with pytest.raises(ConfigurationError) as e:
        wiring.build_graph_exploration(
            names=PromptNames(explorer=None if missing == "prompt" else "p-explorer"),
            prompts=object(),
            model=object(),
            exploration_settings=None if missing == "settings" else settings,
            classify=None if missing == "classify" else classify,
            agent_factory=factory,
        )
    expected = {
        "settings": "exploration settings",
        "classify": "fact classifier",
        "prompt": "JOB_MATCHING_PROMPT_EXPLORER",
        "extra": "deep-agents extra",
    }
    assert [p for p in expected.values() if p in str(e.value)] == [expected[missing]]


def test_enabled_exploration_with_every_piece_builds_without_a_request():
    from job_matching.application.evidence_exploration import LedgerDocuments
    from job_matching.application.graph.exploration import GraphExploration
    from job_matching.infrastructure.deep_agents.explorer import (
        DeepAgentEvidenceExplorer,
    )
    from job_matching.shared.config import PromptNames

    settings, classify = _exploration_pieces()

    class Prompts:
        def get(self, name):
            pytest.fail("no prompt is fetched while building")

    exp = wiring.build_graph_exploration(
        names=PromptNames(explorer="p-explorer"),
        prompts=Prompts(),
        model=object(),
        exploration_settings=settings,
        classify=classify,
        agent_factory=lambda spec: pytest.fail("no agent is built"),
    )
    assert isinstance(exp, GraphExploration) and exp.settings is settings
    documents = LedgerDocuments("A", None)
    explorer = exp.explorer_for(documents)
    assert isinstance(explorer, DeepAgentEvidenceExplorer)
    assert (explorer.documents, explorer.prompt_name) == (documents, "p-explorer")


def test_explorer_prompt_is_optional_until_exploration_is_enabled(monkeypatch):
    import asyncio

    from job_matching.shared.config import PromptNames

    for k, v in PROMPT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("JOB_MATCHING_PROMPT_EXPLORER", " ")
    names = PromptNames()
    assert "explorer" not in names.require()
    with pytest.raises(ConfigurationError, match="JOB_MATCHING_PROMPT_EXPLORER"):
        names.require_explorer()
    monkeypatch.setenv("JOB_MATCHING_PROMPT_EXPLORER", "p-explorer")
    fetched = []

    class Prompts:
        def get(self, name):
            fetched.append(name)

    asyncio.run(wiring.require_prompts(PromptNames(), Prompts()))
    assert "p-explorer" not in fetched
    asyncio.run(wiring.require_prompts(PromptNames(), Prompts(), explorer=True))
    assert fetched[-1] == "p-explorer"


def test_enabled_evaluation_deps_stop_before_any_request(monkeypatch, tmp_path):
    import asyncio

    from job_matching.shared.config import LLMSettings, PromptNames

    for k, v in {**LLM_ENV, **PROMPT_ENV}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("JOB_MATCHING_PROMPT_EXPLORER", "p-explorer")
    opened = []
    monkeypatch.setattr(
        wiring, "open_drive_document_source", lambda **k: opened.append(k)
    )

    class Prompts:
        def get(self, name):
            opened.append(name)

    async def scenario():
        async with wiring.open_evaluation_deps(
            publisher=object(),
            salary=object(),
            prompts=Prompts(),
            llm=LLMSettings(),
            names=PromptNames(),
            kordoc=kordoc_settings(tmp_path),
            api_fallback=False,
            deep_agent_enabled=True,
        ):
            pass

    # No agreed source for the settings or the classifier yet: blocked, no fallback.
    with pytest.raises(ConfigurationError) as e:
        asyncio.run(scenario())
    assert "exploration settings" in str(e.value)
    assert "fact classifier" in str(e.value)
    assert opened == []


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


def test_policy_bundle_loads_the_four_policies_without_defaults(tmp_path):
    bundle = wiring.build_policy_bundle(FIXTURES)
    assert len(bundle.versions) == 4
    assert bundle.posting.id
    with pytest.raises(PrivateResourceUnavailable):
        wiring.build_policy_bundle(tmp_path / "missing")


def test_build_graph_compiles_over_given_collaborators():
    from langgraph.checkpoint.memory import InMemorySaver

    from job_matching.demo import DEMO_SETTINGS, demo_deps

    graph = wiring.build_graph(demo_deps({}), DEMO_SETTINGS, InMemorySaver())
    assert hasattr(graph, "ainvoke")


def test_drive_document_source_is_assembled_mcp_first(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from job_matching.infrastructure.drive import google_drive, google_drive_mcp

    calls = []
    drive = SimpleNamespace(
        client_file="c", token_file="t", project_id="p", mcp_url="u", folder_id="F"
    )
    monkeypatch.setattr(
        google_drive.DriveSettings, "from_env", classmethod(lambda cls, root: drive)
    )
    monkeypatch.setattr(
        google_drive, "authenticate", lambda *a, **k: calls.append("auth") or "creds"
    )
    monkeypatch.setattr(google_drive, "create_drive_service", lambda c: "service")

    @asynccontextmanager
    async def session(credentials, endpoint, *, approver):
        calls.append(("session", credentials, endpoint, approver))
        yield "connection"

    class FakeMCP:
        def __init__(self, connection, service, folder_id):
            calls.append(("mcp", connection, service, folder_id))

        async def discover(self):
            calls.append("discover")

    monkeypatch.setattr(google_drive_mcp, "open_mcp_session", session)
    monkeypatch.setattr(google_drive_mcp, "DriveMCP", FakeMCP)

    async def scenario():
        async with wiring.open_drive_document_source(api_fallback=True) as source:
            return source

    source = asyncio.run(scenario())
    assert calls == [
        "auth",
        ("session", "creds", "u", google_drive_mcp.deny_all),
        ("mcp", "connection", "service", "F"),
        "discover",
    ]
    from job_matching.infrastructure.drive.source import DriveDocumentSource

    assert isinstance(source, DriveDocumentSource)


LLM_ENV = {
    "JOB_MATCHING_LLM_PROVIDER": "openai",
    "JOB_MATCHING_LLM_MODEL": "gpt-6-luna",
    "JOB_MATCHING_LLM_REASONING_EFFORT": "medium",
    "OPENAI_API_KEY": "sk-test-not-real",
}
PROMPT_ENV = {
    f"JOB_MATCHING_PROMPT_{k}": f"fake-{k.lower()}"
    for k in ("EXTRACTION", "TECH_LEAD", "HR_AGENT", "SCREENING", "CHAIR", "QUESTIONS")
}


def test_llm_settings_name_every_missing_value(monkeypatch):
    from job_matching.shared.config import LLMSettings

    with pytest.raises(ConfigurationError) as e:
        LLMSettings().require()
    for name in LLM_ENV:
        assert name in str(e.value)
    for k, v in LLM_ENV.items():
        monkeypatch.setenv(k, v)
    settings = LLMSettings()
    assert settings.require() == ("openai", "gpt-6-luna", "medium", "sk-test-not-real")
    assert "sk-test-not-real" not in repr(settings)
    monkeypatch.setenv("JOB_MATCHING_LLM_PROVIDER", "other")
    with pytest.raises(ValueError):
        LLMSettings()


def test_prompt_names_have_no_defaults(monkeypatch):
    from job_matching.shared.config import PromptNames

    monkeypatch.setenv("JOB_MATCHING_PROMPT_CHAIR", " ")
    with pytest.raises(ConfigurationError) as e:
        PromptNames().require()
    assert "JOB_MATCHING_PROMPT_CHAIR" in str(e.value)
    for k, v in PROMPT_ENV.items():
        monkeypatch.setenv(k, v)
    assert PromptNames().require()["tech_lead"] == "fake-tech_lead"


def test_kordoc_defaults_are_markdown_and_ocr_off_but_paths_are_required(monkeypatch):
    from job_matching.shared.config import KordocRuntimeSettings

    settings = KordocRuntimeSettings()
    assert (settings.output, settings.ocr, settings.max_workers) == (
        "markdown",
        "off",
        1,
    )
    with pytest.raises(ConfigurationError) as e:
        settings.require()
    assert "JOB_MATCHING_KORDOC_NODE_PATH" in str(e.value)
    assert "JOB_MATCHING_KORDOC_TIMEOUT_SECONDS" in str(e.value)


def kordoc_settings(tmp_path):
    from job_matching.shared.config import KordocRuntimeSettings

    node, cli = tmp_path / "node", tmp_path / "cli.js"
    return KordocRuntimeSettings(node_path=node, cli_path=cli, timeout_seconds=20)


def test_kordoc_parser_is_built_from_settings(tmp_path):
    parser = wiring.build_kordoc_parser(kordoc_settings(tmp_path))
    s = parser._settings
    assert (s.output, s.ocr, s.timeout_seconds) == ("markdown", "off", 20)
    assert s.node == tmp_path / "node"


def test_model_collaborators_use_the_named_prompts(monkeypatch):
    from job_matching.application.graph.judges import Judge, Reviewer
    from job_matching.application.graph.questions import QuestionDrafter
    from job_matching.shared.config import LLMSettings, PromptNames

    for k, v in {**LLM_ENV, **PROMPT_ENV}.items():
        monkeypatch.setenv(k, v)
    model = wiring.build_chat_model(LLMSettings())
    assert model.model_name == "gpt-6-luna"
    fields = wiring.build_model_collaborators(PromptNames(), object(), model)
    tech, hr = fields["evaluators"]["Tech Lead"], fields["evaluators"]["HR Agent"]
    assert isinstance(tech, Judge) and (tech.who, tech._prompt_name) == (
        "Tech Lead",
        "fake-tech_lead",
    )
    assert hr._prompt_name == "fake-hr_agent"
    assert isinstance(fields["reviewer"], Reviewer)
    assert isinstance(fields["questions"], QuestionDrafter)
    assert fields["extractor"]._prompt_name == "fake-extraction"


def test_evaluation_deps_check_settings_before_opening_anything(monkeypatch, tmp_path):
    import asyncio

    from job_matching.shared.config import LLMSettings, PromptNames

    opened = []
    monkeypatch.setattr(
        wiring, "open_drive_document_source", lambda **k: opened.append(k)
    )

    async def scenario():
        async with wiring.open_evaluation_deps(
            publisher=object(),
            salary=object(),
            prompts=object(),
            llm=LLMSettings(),
            names=PromptNames(),
            kordoc=kordoc_settings(tmp_path),
            api_fallback=False,
        ):
            pass

    with pytest.raises(ConfigurationError):
        asyncio.run(scenario())
    assert opened == []


def test_evaluation_deps_assemble_production_fields(monkeypatch, tmp_path):
    import asyncio
    from contextlib import asynccontextmanager

    from job_matching.infrastructure.parsers.kordoc_parser import KordocParser
    from job_matching.shared.config import LLMSettings, PromptNames

    for k, v in {**LLM_ENV, **PROMPT_ENV}.items():
        monkeypatch.setenv(k, v)
    events = []

    @asynccontextmanager
    async def drive(**kwargs):
        events.append(("drive", kwargs["api_fallback"]))
        yield "documents"

    async def start(self):
        events.append("kordoc start")

    async def aclose(self):
        events.append("kordoc close")

    monkeypatch.setattr(wiring, "open_drive_document_source", drive)
    monkeypatch.setattr(KordocParser, "start", start)
    monkeypatch.setattr(KordocParser, "aclose", aclose)
    publisher, salary = object(), object()

    class Prompts:
        def get(self, name):
            events.append("prompt")
            return object()

    async def scenario():
        async with wiring.open_evaluation_deps(
            publisher=publisher,
            salary=salary,
            prompts=Prompts(),
            llm=LLMSettings(),
            names=PromptNames(),
            kordoc=kordoc_settings(tmp_path),
            api_fallback=True,
        ) as deps:
            events.append("run")
            return deps

    deps = asyncio.run(scenario())
    assert events == [
        *["prompt"] * 6,
        ("drive", True),
        "kordoc start",
        "run",
        "kordoc close",
    ]
    assert deps.documents == "documents"
    assert isinstance(deps.parser, KordocParser)
    from job_matching.application.evidence import FactExtractor
    from job_matching.infrastructure.privacy.rule_masker import RuleBasedMasker

    assert isinstance(deps.masker, RuleBasedMasker)
    assert isinstance(deps.extractor, FactExtractor)
    assert (deps.publisher, deps.salary) == (publisher, salary)
    assert set(deps.evaluators) == {"Tech Lead", "HR Agent"}
    assert deps.exploration is None  # Deep Agent exploration off by default


def test_tracing_is_off_by_default_and_builds_no_client(monkeypatch):
    from job_matching.application.tracing import NO_TRACING

    monkeypatch.delenv("JOB_MATCHING_TRACING_ENABLED", raising=False)
    monkeypatch.setattr(
        wiring, "_langfuse_client", lambda s: pytest.fail("client built")
    )
    assert wiring.build_run_tracer(Settings()) is NO_TRACING


def test_require_prompts_names_the_variable_not_the_prompt(monkeypatch):
    import asyncio

    from job_matching.shared.config import PromptNames
    from job_matching.shared.errors import PromptUnavailable

    for field in ("extraction", "tech_lead", "hr_agent", "screening", "chair"):
        monkeypatch.setenv(f"JOB_MATCHING_PROMPT_{field.upper()}", f"p-{field}")
    monkeypatch.setenv("JOB_MATCHING_PROMPT_QUESTIONS", "p-questions")
    fetched = []

    class Prompts:
        def get(self, name):
            fetched.append(name)
            if name == "p-extraction":
                raise PromptUnavailable("Prompt 'p-extraction' could not be fetched")
            return object()

    with pytest.raises(PromptUnavailable, match="JOB_MATCHING_PROMPT_EXTRACTION"):
        asyncio.run(wiring.require_prompts(PromptNames(), Prompts()))
    assert fetched == ["p-extraction"]


@pytest.mark.parametrize("value", ["", " "])
def test_notion_write_switches_are_off_when_blank_or_unset(monkeypatch, value):
    monkeypatch.setenv("NOTION_MCP_CARD_WRITES", value)
    monkeypatch.setenv("NOTION_PROD_WRITES_ENABLED", value)
    assert NotionMCPSettings().card_writes is False
    assert NotionSettings().prod_writes_enabled is False
    monkeypatch.delenv("NOTION_MCP_CARD_WRITES")
    monkeypatch.delenv("NOTION_PROD_WRITES_ENABLED")
    assert NotionMCPSettings().card_writes is False
    assert NotionSettings().prod_writes_enabled is False


def test_card_publisher_is_built_without_a_request_and_needs_url_and_token():
    from job_matching.application.cards.publishing import CardPublishingService

    url = "http://127.0.0.1:8102/mcp"
    publisher = wiring.build_card_publisher(
        NotionMCPSettings(url=url, auth_token=NOTION_MCP_TOKEN)
    )
    assert isinstance(publisher, CardPublishingService)
    assert NOTION_MCP_TOKEN not in repr(publisher)
    with pytest.raises(ConfigurationError, match="NOTION_MCP_AUTH_TOKEN"):
        wiring.build_card_publisher(NotionMCPSettings(url=url, auth_token=""))


def test_notion_mcp_app_registers_card_writes_only_when_switched_on(monkeypatch):
    from job_matching.infrastructure.notion import server as notion_server

    built = []
    real = notion_server.create_server

    def spy(*args, **kwargs):
        built.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(notion_server, "create_server", spy)
    off = NotionMCPSettings(port=8102, auth_token=NOTION_MCP_TOKEN)
    on = NotionMCPSettings(port=8102, auth_token=NOTION_MCP_TOKEN, card_writes=True)
    wiring.build_notion_mcp_app(notion_settings(), off)
    wiring.build_notion_mcp_app(notion_settings(), on)
    assert [b["card_writes"] for b in built] == [False, True]
    assert {b["environment"] for b in built} == {"dev"}
    assert all(b["prod_writes_enabled"] is False for b in built)


def test_prod_card_writes_need_the_prod_lock_released():
    from job_matching.infrastructure.mcp.errors import BoundaryError

    on = NotionMCPSettings(port=8102, auth_token=NOTION_MCP_TOKEN, card_writes=True)
    with pytest.raises(BoundaryError):
        wiring.build_notion_mcp_app(notion_settings(env="prod"), on)
    unlocked = notion_settings(env="prod", prod_writes_enabled=True)
    assert callable(wiring.build_notion_mcp_app(unlocked, on))
