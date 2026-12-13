"""The Notion card schema CLI on a fake database: dry-run, DEV apply, PROD refusal."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from job_matching import notion_schema
from job_matching.infrastructure.notion import schema


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return sys.modules[name]


fake = _load(
    "fake_notion_cards",
    Path(__file__).parent / "infrastructure" / "notion" / "fake_notion_cards.py",
)
PROD_DATABASE_ID = "99999999888877776666555555555555"
PROD_TOKEN = "ntn_fake_prod_token_for_tests_only"


@pytest.fixture
def dev_env(monkeypatch):
    monkeypatch.setenv("NOTION_ENV", "dev")
    monkeypatch.setenv("NOTION_DEV_TOKEN", fake.TOKEN)
    monkeypatch.setenv("NOTION_DEV_DATABASE_ID", fake.DATABASE_ID)
    monkeypatch.setenv("NOTION_PROD_TOKEN", PROD_TOKEN)
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", PROD_DATABASE_ID)


def run(notion, *argv) -> int:
    return notion_schema.main(list(argv), env_file=None, transport=notion.transport())


def full_schema() -> dict:
    return {
        p.name: {"type": p.type, p.type: {"options": [{"name": o} for o in p.options]}}
        for p in schema.CARD_PROPERTIES
    }


def assert_no_secrets(captured) -> None:
    text = captured.out + captured.err
    for secret in (fake.TOKEN, PROD_TOKEN, fake.DATABASE_ID, fake.DATA_SOURCE_ID):
        assert secret not in text
    assert PROD_DATABASE_ID not in text


def test_dry_run_is_the_default_and_only_reads(dev_env, capsys):
    notion = fake.FakeCardNotion()
    assert run(notion) == notion_schema.PENDING
    assert {r.method for r in notion.requests} == {"GET"}
    out = capsys.readouterr()
    lines = out.out.splitlines()
    assert "environment: dev" in lines[0] and "mode: dry-run" in lines[0]
    assert "  add      트랙 (select) — options: 신입, 경력" in lines
    assert sum(line.startswith("  add ") for line in lines) == 14
    assert lines[-1] == "summary: add 14 · blocked 0"
    assert_no_secrets(out)


def test_apply_on_dev_adds_only_missing_properties(dev_env, capsys):
    notion = fake.FakeCardNotion()
    assert run(notion, "--apply") == notion_schema.OK
    (patch,) = [r for r in notion.requests if r.method == "PATCH"]
    assert patch.url.path == f"/v1/data_sources/{fake.DATA_SOURCE_ID}"
    sent = json.loads(patch.content)["properties"]
    assert set(sent) == set(schema.BY_NAME) - {"이름"}
    assert schema.compare(notion.properties).ok
    out = capsys.readouterr()
    assert "nothing to do" in out.out.split("mode: after apply")[1]
    assert_no_secrets(out)
    # A second apply finds nothing to add and writes nothing.
    assert run(notion, "--apply") == notion_schema.OK
    assert len([r for r in notion.requests if r.method == "PATCH"]) == 1


def test_apply_is_refused_on_prod_before_any_request(dev_env, monkeypatch, capsys):
    monkeypatch.setenv("NOTION_ENV", "prod")
    notion = fake.FakeCardNotion()
    assert run(notion, "--apply") == notion_schema.REFUSED
    assert notion.requests == []
    out = capsys.readouterr()
    assert "refused" in out.err and "NOTION_ENV=dev" in out.err
    assert_no_secrets(out)


def test_apply_is_refused_when_dev_points_at_the_prod_database(
    dev_env, monkeypatch, capsys
):
    dashed = "-".join(
        (
            fake.DATABASE_ID[:8],
            fake.DATABASE_ID[8:12],
            fake.DATABASE_ID[12:16],
            fake.DATABASE_ID[16:20],
            fake.DATABASE_ID[20:],
        )
    )
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", dashed.upper())
    notion = fake.FakeCardNotion()
    assert run(notion, "--apply") == notion_schema.REFUSED
    assert notion.requests == []
    assert_no_secrets(capsys.readouterr())


def test_a_wrong_type_blocks_apply_and_changes_nothing(dev_env, capsys):
    props = full_schema()
    props["순위"] = {"type": "rich_text", "rich_text": {}}
    props.pop("트랙")
    notion = fake.FakeCardNotion(props)
    assert run(notion, "--apply") == notion_schema.REFUSED
    assert {r.method for r in notion.requests} == {"GET"}
    out = capsys.readouterr().out
    assert "  blocked  순위 (number) — actual: rich_text" in out
    assert "blocked: fix the listed properties by hand" in out


def test_a_renamed_title_is_reported_not_renamed(dev_env, capsys):
    props = full_schema()
    props.pop("이름")
    props["Name"] = {"type": "title", "title": {}}
    notion = fake.FakeCardNotion(props)
    assert run(notion, "--apply") == notion_schema.REFUSED
    assert {r.method for r in notion.requests} == {"GET"}
    assert "  blocked  이름 (title)" in capsys.readouterr().out
    assert "Name" in notion.properties and "이름" not in notion.properties


def test_missing_options_are_planned_and_added_on_dev(dev_env, capsys):
    props = full_schema()
    props["HR 결정"] = {
        "type": "select",
        "select": {"options": [{"id": "opt1", "name": "미검토", "color": "gray"}]},
    }
    notion = fake.FakeCardNotion(props)
    assert run(notion) == notion_schema.PENDING
    out = capsys.readouterr().out
    assert "  add      HR 결정 (select) — add options: 면접 진행, 보류, 미진행" in out
    assert run(notion, "--apply") == notion_schema.OK
    (patch,) = [r for r in notion.requests if r.method == "PATCH"]
    options = json.loads(patch.content)["properties"]["HR 결정"]["select"]["options"]
    assert options[0] == {"id": "opt1", "name": "미검토", "color": "gray"}
    assert [o["name"] for o in options[1:]] == ["면접 진행", "보류", "미진행"]
    assert schema.compare(notion.properties).ok


def test_prod_apply_runs_only_when_the_root_enables_prod_writes(dev_env, monkeypatch):
    monkeypatch.setenv("NOTION_ENV", "prod")
    monkeypatch.setenv("NOTION_PROD_TOKEN", fake.TOKEN)
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", fake.DATABASE_ID)
    notion = fake.FakeCardNotion()
    assert run(notion, "--apply") == notion_schema.REFUSED
    assert notion.requests == []
    code = notion_schema.main(
        ["--apply"],
        env_file=None,
        transport=notion.transport(),
        prod_writes_enabled=True,
    )
    assert code == notion_schema.OK and schema.compare(notion.properties).ok


def test_a_matching_schema_needs_nothing(dev_env, capsys):
    notion = fake.FakeCardNotion(full_schema())
    assert run(notion) == notion_schema.OK
    assert "nothing to do" in capsys.readouterr().out


def test_dry_run_on_prod_only_reads(dev_env, monkeypatch, capsys):
    monkeypatch.setenv("NOTION_ENV", "prod")
    monkeypatch.setenv("NOTION_PROD_TOKEN", fake.TOKEN)
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", fake.DATABASE_ID)
    notion = fake.FakeCardNotion()
    assert run(notion) == notion_schema.PENDING
    assert {r.method for r in notion.requests} == {"GET"}
    assert "environment: prod" in capsys.readouterr().out


def test_configuration_and_api_errors_exit_with_one(dev_env, monkeypatch, capsys):
    monkeypatch.delenv("NOTION_ENV")
    assert run(fake.FakeCardNotion()) == notion_schema.ERROR
    assert "NOTION_ENV" in capsys.readouterr().err

    monkeypatch.setenv("NOTION_ENV", "dev")
    monkeypatch.setenv("NOTION_DEV_TOKEN", "ntn_wrong_token_for_tests_only")
    assert run(fake.FakeCardNotion()) == notion_schema.ERROR
    err = capsys.readouterr().err
    assert "status=401" in err and "ntn_wrong_token" not in err


def test_env_file_does_not_override_the_process(dev_env, monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("NOTION_ENV=dev\n", encoding="utf-8")
    monkeypatch.setenv("NOTION_ENV", "prod")
    notion = fake.FakeCardNotion()
    code = notion_schema.main(["--apply"], env_file=env, transport=notion.transport())
    assert code == notion_schema.REFUSED and notion.requests == []


def test_prod_apply_reads_the_lock_from_notion_prod_writes_enabled(
    dev_env, monkeypatch
):
    monkeypatch.setenv("NOTION_ENV", "prod")
    monkeypatch.setenv("NOTION_PROD_TOKEN", fake.TOKEN)
    monkeypatch.setenv("NOTION_PROD_DATABASE_ID", fake.DATABASE_ID)
    for value, expected in (("", notion_schema.REFUSED), ("true", notion_schema.OK)):
        monkeypatch.setenv("NOTION_PROD_WRITES_ENABLED", value)
        notion = fake.FakeCardNotion()
        assert run(notion, "--apply") == expected
