"""Local demo batch: the real graph and use cases over synthetic stand-ins."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from job_matching import wiring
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
from job_matching.demo import DEMO_SETTINGS, demo_deps
from job_matching.demo.__main__ import FIXTURE_POLICIES, main
from job_matching.demo.applications import demo_batch
from job_matching.demo.collaborators import DEMO_PHONE, DemoSalary

SAMPLE = Path(__file__).parents[2] / "fixtures" / "demo" / "batch-report.json"


def sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def test_run_reproduces_the_committed_sample(tmp_path):
    """The sample the screens use is exactly what the demo produces."""
    out = tmp_path / "report.json"
    assert (
        main(["run", "--batch-id", "demo-sample", "--out", str(out)], env_file=None)
        == 0
    )
    assert json.loads(out.read_text(encoding="utf-8")) == sample()


def test_report_covers_every_screen_path():
    report = BatchReport.model_validate(sample())
    assert report.synthetic is True
    by_status = {}
    for a in report.applicants:
        by_status.setdefault(a.status, []).append(a)
    assert set(by_status) == {"selected", "not_selected", "excluded"}
    for a in by_status["selected"]:
        assert a.card_markdown and a.card_url.startswith("local://")
        assert a.questions == 1
    for a in by_status["not_selected"]:
        assert a.rank and not a.card_markdown and not a.card_url
    assert {i.stage for a in by_status["excluded"] for i in a.issues} == {"파싱"}
    assert {a.salary_status for a in report.applicants} >= {
        "success",
        "failed",
        "not_applicable",
    }
    assert "ran" in {a.supplement for a in report.applicants}
    assert any(a.score and a.score.unknown for a in report.applicants)
    assert any(a.score and a.score.unresolved for a in report.applicants)
    ranked = [a for a in report.applicants if a.rank]
    assert report.applicants[: len(ranked)] == ranked  # ranked applicants first
    scopes = [a.rank.scope for a in ranked]
    assert scopes == sorted(scopes, key=scopes.index)  # one block per scope
    for scope in set(scopes):
        ranks = [a.rank.rank for a in ranked if a.rank.scope == scope]
        assert ranks == sorted(ranks)  # rank order within the scope
    assert report.counts.selected == sum(s.selected for s in report.selections)


def test_report_never_carries_band_amounts_or_the_phone():
    text = SAMPLE.read_text(encoding="utf-8")
    assert DEMO_PHONE not in text
    for applicant in sample()["applicants"]:
        assert "salary" not in applicant  # level and status only
        assert set(applicant) >= {"salary_level", "salary_status"}


def run(coro):
    return asyncio.run(coro)


def test_start_resume_show_on_one_checkpointer():
    async def scenario():
        saver = InMemorySaver(serde=wiring.build_checkpoint_serde())
        bundle = wiring.build_policy_bundle(FIXTURE_POLICIES)
        applications, files = demo_batch()
        graph = wiring.build_graph(demo_deps(files), DEMO_SETTINGS, saver)
        first = build_batch_report(
            await start_batch(graph, bundle, "b1", applications), synthetic=True
        )
        again = build_batch_report(
            await resume_batch(graph, bundle, "b1"), synthetic=True
        )
        shown = await report_batch(graph, bundle, "b1", synthetic=True)
        missing = await report_batch(graph, bundle, "nope", synthetic=True)
        with pytest.raises(BatchError):
            await start_batch(graph, bundle, "b1", applications)
        stored = repr(saver.storage) + repr(saver.writes) + repr(saver.blobs)
        return first, again, shown, missing, stored

    first, again, shown, missing, stored = run(scenario())
    assert first == again == shown
    assert missing is None
    assert DEMO_PHONE not in stored  # masked before State and checkpoints


def test_a_real_adapter_replaces_one_stand_in():
    _, files = demo_batch()
    real = object()
    deps = demo_deps(files, salary=real)
    assert deps.salary is real
    assert type(demo_deps(files).salary) is DemoSalary


def test_cli_salary_mcp_uses_the_wiring_builder(tmp_path):
    with patch.object(wiring, "build_salary_reference", return_value=DemoSalary()) as b:
        out = tmp_path / "r.json"
        assert (
            main(
                ["run", "--batch-id", "b2", "--salary", "mcp", "--out", str(out)],
                env_file=None,
            )
            == 0
        )
    b.assert_called_once()


def test_cli_show_and_resume_need_a_stored_batch(capsys):
    assert main(["show"], env_file=None) == 2
    assert "--batch-id" in capsys.readouterr().err
    assert main(["show", "--batch-id", "nope"], env_file=None) == 1
    assert "does not exist" in capsys.readouterr().err
    assert main(["resume", "--batch-id", "nope"], env_file=None) == 1


def test_cli_schema_describes_the_report(capsys):
    assert main(["schema"], env_file=None) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["title"] == "BatchReport"
    assert "applicants" in schema["properties"]


def test_cli_run_without_id_picks_a_demo_id(capsys):
    assert main(["run"], env_file=None) == 0
    assert json.loads(capsys.readouterr().out)["batch_id"].startswith("demo-")


def test_sample_scores_both_tracks_with_the_fixture_policy():
    """The public fixture weighs 신입 and 경력: both tracks are ranked and selected."""
    report = BatchReport.model_validate(sample())
    new_grads = [a for a in report.applicants if a.track == "신입"]
    assert {a.application_id for a in new_grads} == {"D06", "N01", "N02", "N03"}
    assert all(a.rank and a.rank.scope == "신입" and not a.issues for a in new_grads)
    scopes = {s.scope: s for s in report.selections}
    assert set(scopes) == {"신입", "경력"}
    assert scopes["신입"].selected and scopes["경력"].selected


def evaluate_demo(policy_dir: Path):
    async def scenario():
        bundle = wiring.build_policy_bundle(policy_dir)
        applications, files = demo_batch()
        graph = wiring.build_graph(demo_deps(files), DEMO_SETTINGS, InMemorySaver())
        return bundle, await start_batch(graph, bundle, "tracks", applications)

    return run(scenario())


def test_each_track_is_scored_with_its_own_weights():
    from job_matching.application.graph.batch import latest_results
    from job_matching.domain.eval_weights import score_results

    bundle, state = evaluate_demo(FIXTURE_POLICIES)
    weights = bundle.evaluation.weights
    assert weights["신입"] != weights["경력"]
    scored = [r for r in latest_results(state["results"]) if r.score is not None]
    assert {r.track for r in scored} == {"신입", "경력"}
    for r in scored:
        assert r.score == score_results(r.criteria, weights[r.track])
    report = BatchReport.model_validate_json(
        build_batch_report(state, synthetic=True).model_dump_json()
    )
    by_id = {a.application_id: a for a in report.applicants}
    for normal, unknown, review, track in [
        ("D01", "D08", "D09", "경력"),
        ("N01", "N02", "N03", "신입"),
    ]:
        assert {by_id[i].track for i in (normal, unknown, review)} == {track}
        for i in (normal, unknown, review):
            assert by_id[i].rank and by_id[i].rank.scope == track
        assert not by_id[normal].score.unknown and not by_id[normal].score.unresolved
        assert by_id[unknown].score.unknown == ["C4"]
        assert by_id[review].score.unresolved == ["C3"]


def test_a_track_without_weights_ends_with_a_policy_issue(tmp_path):
    """Test-only policy: the fixture with the 신입 weights removed."""
    import shutil

    import yaml

    folder = tmp_path / "policy"
    shutil.copytree(wiring.resolve_from_root(FIXTURE_POLICIES), folder)
    path = folder / "fde-evaluation-policy.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    del data["weights"]["신입"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    _, state = evaluate_demo(folder)
    report = build_batch_report(state, synthetic=True)
    for a in report.applicants:
        if a.track == "신입":
            assert a.status == "excluded" and [i.stage for i in a.issues] == ["정책"]
        else:
            assert not any(i.stage == "정책" for i in a.issues)
    assert {(s.scope, s.n) for s in report.selections} >= {("신입", 0)}
