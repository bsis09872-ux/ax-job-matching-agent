"""Applicant subgraph: extraction, consensus wiring, supplement, salary, issues."""

import graph_support as s
import pytest

from job_matching.application.graph.applicant import build_applicant_graph
from job_matching.application.graph.runtime import GraphSettings, Retry

pytestmark = pytest.mark.asyncio


async def run(world: s.World, app=None, settings=s.SETTINGS, **policy) -> dict:
    b = s.bundle()
    app = app or s.application("A")
    graph = build_applicant_graph(world.deps(), settings)
    return await graph.ainvoke(
        {
            "application": app,
            "posting": b.posting,
            "policy": b.evaluation.model_copy(update=policy),
        }
    )


def world_with(*resume, portfolio=None) -> s.World:
    w = s.World()
    w.documents.files["A-resume"] = s.document(*resume)
    if portfolio is not None:
        w.documents.files["A-portfolio"] = s.document(*portfolio)
    return w


def statuses(out) -> dict:
    return {c: (r.grade, r.status) for c, r in out["result"].criteria.items()}


# ── consensus ───────────────────────────────────────────


async def test_agreement_confirms_every_criterion_in_one_round():
    w = world_with(*s.STRONG)
    out = await run(w)
    assert out["result"].rankable
    assert {st for _, st in statuses(out).values()} == {"확정"}
    assert out["consensus_round"] == 1
    assert out["disagreements"] == []
    assert w.reviewer.calls == 0
    assert out["result"].risks  # HR Agent risks reach the result
    assert out["result"].model_name == "fake-model"


async def test_conflict_is_reviewed_and_owner_re_grades_only_that_criterion():
    w = world_with(*s.STRONG, "이의 C2 사실 2 x")
    out = await run(w)
    assert statuses(out)["C2"] == (2, "확정")
    assert out["consensus_round"] == 2
    assert [(d.round, d.criterion_id, d.kind) for d in out["disagreements"]] == [
        (1, "C2", "사실 충돌")
    ]
    assert w.reviewer.calls == 1
    second = w.tech.requests[-1]
    assert (second.round, second.focus, [r.criterion_id for r in second.reviews]) == (
        2,
        ["C2"],
        ["C2"],
    )
    assert w.hr.calls == 1  # the challenger is not re-run


async def test_unresolved_conflict_becomes_review_needed_without_a_grade():
    w = world_with(*s.STRONG, "이의 C2 해석 2 x")
    w.tech.yield_on_review = False
    out = await run(w)
    assert statuses(out)["C2"] == (None, "검토 필요")
    assert out["result"].score.unresolved == ["C2"]
    assert out["consensus_round"] == 2  # max_rounds of the fixture policy


async def test_missing_evidence_stays_unknown_without_a_portfolio():
    w = world_with(*(line for line in s.STRONG if not line.startswith("C3")))
    out = await run(w)
    assert statuses(out)["C3"] == (None, "unknown")
    assert out["result"].score.unknown == ["C3"]
    assert out["result"].supplement.ran == 0


async def test_invalid_output_is_re_requested_with_the_issues():
    w = world_with(*s.STRONG)
    w.tech.bad_first = 1
    out = await run(w)
    assert out["result"].rankable
    assert w.tech.calls == 2
    assert w.tech.requests[1].issues


async def test_output_that_stays_invalid_is_a_system_issue_not_unknown():
    w = world_with(*s.STRONG)
    w.hr.always_bad = True
    out = await run(w)
    (issue,) = out["result"].issues
    assert (issue.stage, issue.retries) == ("평가 출력", 1)
    assert issue.detail.startswith("HR Agent: 출력 검증 실패")
    assert not out["result"].rankable
    assert out["result"].criteria == {}


async def test_evaluator_call_failure_is_a_system_issue():
    w = world_with(*s.STRONG)
    w.tech.fail = -1
    out = await run(w)
    (issue,) = out["result"].issues
    assert issue.detail == "Tech Lead: 호출 실패 (TimeoutError)"
    assert issue.retries == 1


# ── supplement ──────────────────────────────────────────

NO_C3 = tuple(line for line in s.STRONG if not line.startswith("C3"))


async def test_portfolio_fills_an_unknown_and_rounds_continue():
    w = world_with(*NO_C3, portfolio=("C3 3 portfolio",))
    out = await run(w, s.application("A", portfolio=True))
    assert statuses(out)["C3"] == (3, "확정")
    record = out["result"].supplement
    assert (record.ran, record.unknown_before, record.unknown_after) == (
        1,
        ["C3"],
        [],
    )
    new = [f for f in out["result"].facts if f.id in record.added_fact_ids]
    assert [f.source for f in new] == ["포트폴리오"]
    assert out["consensus_round"] == 2  # continued from round 1
    assert [r.focus for r in w.tech.requests] == [[], ["C3"]]
    assert out.get("focus") == []


async def test_portfolio_without_the_evidence_keeps_the_unknown():
    w = world_with(*NO_C3, portfolio=("C1 2 other",))
    out = await run(w, s.application("A", portfolio=True))
    record = out["result"].supplement
    assert (record.ran, record.failed, record.unknown_after) == (1, False, ["C3"])
    assert statuses(out)["C3"] == (None, "unknown")
    assert w.documents.calls["A-portfolio"] == 1  # max_supplements is 1


async def test_failed_supplement_keeps_the_evaluation():
    w = world_with(*NO_C3)
    w.documents.fail["A-portfolio"] = -1
    out = await run(w, s.application("A", portfolio=True))
    record = out["result"].supplement
    assert (record.ran, record.failed, record.unknown_after) == (1, True, ["C3"])
    assert out["result"].rankable
    assert out["result"].issues == []


async def test_no_supplement_when_nothing_is_unknown():
    w = world_with(*s.STRONG, portfolio=("C3 4 better",))
    out = await run(w, s.application("A", portfolio=True))
    assert out["result"].supplement.ran == 0
    assert w.documents.calls["A-portfolio"] == 0


async def test_one_portfolio_is_read_once_even_if_more_passes_are_allowed():
    w = world_with(*NO_C3, portfolio=("C1 2 other",))
    out = await run(w, s.application("A", portfolio=True), max_supplements=2)
    record = out["result"].supplement
    assert (record.ran, record.failed, record.unknown_after) == (1, False, ["C3"])
    assert record.added_fact_ids  # the first pass's record is kept
    assert w.documents.calls["A-portfolio"] == 1


async def test_no_supplement_when_the_policy_allows_none():
    w = world_with(*NO_C3, portfolio=("C3 3 portfolio",))
    out = await run(w, s.application("A", portfolio=True), max_supplements=0)
    assert out["result"].supplement.ran == 0
    assert statuses(out)["C3"] == (None, "unknown")
    assert w.documents.calls["A-portfolio"] == 0


# The two tests below pin how rounds behave after a supplement; whether a
# supplement may pass max_rounds is a domain question still open (guide §7).


async def test_supplement_after_the_rounds_are_used_up_regrades_once_without_review():
    w = world_with(*NO_C3, "이의 C2 사실 2 x", portfolio=("C3 3 portfolio",))
    out = await run(w, s.application("A", portfolio=True))  # max_rounds is 2
    assert statuses(out)["C3"] == (3, "확정")
    assert [(r.round, r.focus) for r in w.tech.requests] == [
        (1, []),
        (2, ["C2"]),
        (3, ["C3"]),
    ]
    assert out["consensus_round"] == 3  # one past max_rounds
    assert w.reviewer.calls == 1  # no review after the limit


async def test_conflict_found_after_the_supplement_is_left_for_review():
    w = world_with(*NO_C3, portfolio=("C3 3 portfolio", "이의 C3 해석 2 x"))
    out = await run(w, s.application("A", portfolio=True))
    assert statuses(out)["C3"] == (None, "검토 필요")
    assert out["consensus_round"] == 2
    assert w.reviewer.calls == 0  # the limit leaves no round for a review
    assert out["result"].score.unresolved == ["C3"]


# ── intake and the ledger ───────────────────────────────


async def test_unreadable_resume_is_a_parsing_issue():
    w = world_with(*s.STRONG)
    w.documents.fail["A-resume"] = -1
    out = await run(w)
    assert out["result"].salary_status == "not_applicable"  # pending never ends a run
    assert "salary_retry" not in out
    (issue,) = out["result"].issues
    assert (issue.stage, issue.retries) == ("파싱", 1)
    assert "OSError" in issue.detail
    assert not out["result"].rankable


async def test_too_little_text_is_a_parsing_issue():
    w = s.World()
    w.documents.files["A-resume"] = "짧음".encode()
    out = await run(w)
    (issue,) = out["result"].issues
    assert issue.stage == "파싱"
    assert "짧음" not in issue.detail  # validation input is never copied


async def test_quote_mismatch_is_fed_back_and_re_extracted():
    w = world_with(*s.STRONG)
    w.extractor.bad_first = 1
    out = await run(w)
    assert out["result"].rankable
    assert w.extractor.feedback[0] == [] and w.extractor.feedback[1]
    assert all("원문에 없는" not in m for m in w.extractor.feedback[1])


async def test_quote_mismatch_that_persists_is_a_ledger_issue():
    w = world_with(*s.STRONG)
    w.extractor.always_bad = True
    out = await run(w)
    (issue,) = out["result"].issues
    assert issue.stage == "근거 장부"
    assert not out["result"].rankable


async def test_unmasked_text_never_reaches_state():
    w = world_with(*s.STRONG)
    out = await run(w, s.application("A", portfolio=False))
    assert w.masker.seen_raw == 1
    assert all(d.masked for d in out["ledger"].documents)
    assert s.PHONE not in repr(out)


async def test_years_unknown_is_not_applicable():
    w = world_with(*(line for line in s.STRONG if not line.startswith("연차")))
    out = await run(w)
    assert out["result"].salary_status == "not_applicable" and w.salary.calls == 0


async def test_no_final_result_keeps_pending():
    for broken in ("resume", "extract", "evaluate"):
        w = world_with(*s.STRONG)
        if broken == "resume":
            w.documents.fail["A-resume"] = -1
        elif broken == "extract":
            w.extractor.always_bad = True
        else:
            w.tech.fail = -1
        out = await run(w)
        assert out["result"].issues and out["result"].salary_status != "pending"


async def test_missing_track_weights_is_a_policy_issue():
    w = world_with(*s.STRONG)
    weights = s.bundle().evaluation.weights
    out = await run(
        w, s.application("A", track="신입"), weights={"경력": weights["경력"]}
    )
    assert [i.stage for i in out["result"].issues] == ["정책"]
    assert not out["result"].rankable


async def test_each_track_is_scored_with_its_own_weights():
    scores = {}
    for track in ("신입", "경력"):
        out = await run(world_with(*s.STRONG), s.application("A", track=track))
        assert out["result"].rankable
        scores[track] = out["result"].score
    assert scores["신입"] != scores["경력"]


# ── salary reference (graceful degradation) ─────────────


async def test_salary_found():
    w = world_with(*s.STRONG)
    out = await run(w)
    assert out["salary_status"] == out["result"].salary_status == "success"
    assert out["result"].salary.level == "L3"
    assert out["salary_retry"].attempts == 1


async def test_salary_not_attempted_without_a_usable_base_pay():
    w = world_with(*(line for line in s.STRONG if not line.startswith("희망")))
    out = await run(w)
    assert out["result"].salary_status == "not_applicable"
    assert w.salary.calls == 0
    assert out["result"].salary is None
    assert out["result"].rankable


async def test_salary_failure_is_recorded_and_evaluation_goes_on():
    ok = await run(world_with(*s.STRONG))
    w = world_with(*s.STRONG)
    w.salary.fail = -1
    out = await run(w)
    assert out["result"].salary_status == "failed"
    info = out["salary_retry"]
    assert (info.attempts, info.error) == (2, "ConnectionError")
    assert (info.years, info.base_pay) == (5.0, 6000)  # kept for a later retry
    assert out["result"].rankable
    assert out["result"].salary is None
    assert out["result"].issues == []  # not a system issue of the evaluation
    assert out["result"].score == ok["result"].score


async def test_salary_retry_within_the_limit_succeeds():
    w = world_with(*s.STRONG)
    w.salary.fail = 1
    out = await run(w)
    assert (out["result"].salary_status, out["salary_retry"].attempts) == (
        "success",
        2,
    )


# ── settings ────────────────────────────────────────────


async def test_settings_are_validated():
    with pytest.raises(ValueError):
        Retry(attempts=0)
    with pytest.raises(ValueError):
        GraphSettings(
            io_retry=Retry(1),
            llm_retry=Retry(1),
            output_fix_attempts=-1,
            model_name="m",
        )


async def test_backoff_uses_the_injected_sleep():
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    w = world_with(*s.STRONG)
    w.salary.fail = 2
    deps = w.deps()
    deps = type(deps)(**{**deps.__dict__, "sleep": sleep})
    b = s.bundle()
    settings = GraphSettings(
        io_retry=Retry(3, backoff_seconds=0.5),
        llm_retry=Retry(1),
        output_fix_attempts=0,
        model_name="m",
    )
    graph = build_applicant_graph(deps, settings)
    await graph.ainvoke(
        {
            "application": s.application("A"),
            "posting": b.posting,
            "policy": b.evaluation,
        }
    )
    assert slept == [0.5, 1.0]
