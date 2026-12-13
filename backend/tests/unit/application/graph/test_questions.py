"""예상 면접 질문 (QuestionDrafter · WBS 3.10) 테스트 — 가짜 모델과 가짜 프롬프트로 본다.

모델이 무엇을 보는지 (기준의 상태 · 이의 · 위험 · 희망 기본급 확인이 필요한가) 와 무엇을 보지 못하는지
(등급 · 금액), 평가 결과와 어긋난 질문지가 걸러지는지, 배치 그래프의 질문 자리에 꽂혀 카드까지 가는지 본다.
평가 결과는 지원자 그래프를 가짜 협력자로 돌려 만든다. 프롬프트 글과 모델은 모두 가짜다.
"""

import re

import graph_support as s
import pytest

from job_matching.application.graph.applicant import build_applicant_graph
from job_matching.application.graph.batch import build_batch_graph
from job_matching.application.graph.questions import (
    QuestionDrafter,
    problems,
    variables,
)
from job_matching.application.use_cases.batch import start_batch
from job_matching.domain.state import CRITERIA, EvaluationResult, Question

pytestmark = pytest.mark.asyncio

TEMPLATE = (
    "트랙 {{track}}\n"
    "공고\n{{posting}}\n"
    "사실\n{{facts}}\n"
    "기준\n{{criteria}}\n"
    "위험\n{{risks}}\n"
    "희망 기본급 확인: {{pay}}"
)
OPEN_RESUME = ("C1 4 a", "C2 3 b", "C4 2 d", "C5 3 e", "연차 5", "이의 C2 해석 2 x")


async def evaluated(*resume: str) -> EvaluationResult:
    world = s.World()
    world.documents.files["A-resume"] = s.document(*resume)
    world.tech.yield_on_review = False
    b = s.bundle()
    out = await build_applicant_graph(world.deps(), s.SETTINGS).ainvoke(
        {
            "application": s.application("A"),
            "posting": b.posting,
            "policy": b.evaluation,
        }
    )
    return out["result"]


def by_status(schema, messages):
    """확정이 아닌 기준마다 직무 질문 하나, 확인이 필요하면 희망 기본급 질문, 문화 질문 하나."""
    text = messages[-1]["content"]
    questions = [
        Question(interview="직무", source=status, criterion_id=c, text=f"합성 질문 {c}")
        for c, status in re.findall(r"^(C\d) .* · (unknown|검토 필요) · ", text, re.M)
    ]
    if text.endswith("확인: 필요"):
        questions.append(
            Question(interview="문화", source="희망 기본급", text="합성 보상 질문")
        )
    questions.append(
        Question(interview="문화", source="문화 가치", text="합성 문화 질문")
    )
    return schema(questions=questions)


def drafter(answer=by_status) -> QuestionDrafter:
    return QuestionDrafter("fake-questions", s.Prompts(TEMPLATE), s.Model(answer))


# ── 모델이 보는 것 ──────────────────────────────────────


async def test_variables_show_the_open_criteria_without_grades():
    result = await evaluated(*OPEN_RESUME)
    assert (result.criteria["C2"].status, result.criteria["C3"].status) == (
        "검토 필요",
        "unknown",
    )

    values = variables(result, s.bundle().posting)
    assert set(values) == {"track", "posting", "facts", "criteria", "risks", "pay"}
    lines = dict(line.split(" ", 1) for line in values["criteria"].splitlines())
    assert lines["C1"] == f"{CRITERIA['C1']} · 확정"
    assert lines["C3"].startswith(f"{CRITERIA['C3']} · unknown · 근거 ")
    assert " · 이의: " in lines["C2"] and " · 이의: " not in lines["C3"]
    assert result.risks and values["risks"] != "없음"


async def test_pay_is_asked_only_when_the_salary_could_not_be_compared():
    posting = s.bundle().posting
    unclear = await evaluated(*OPEN_RESUME)
    known = await evaluated(*s.STRONG)
    failed = known.model_copy(update={"salary": None, "salary_status": "failed"})
    assert (unclear.salary_status, variables(unclear, posting)["pay"]) == (
        "not_applicable",
        "필요",
    )
    assert (known.salary_status, variables(known, posting)["pay"]) == (
        "success",
        "필요 없음",
    )
    assert variables(failed, posting)["pay"] == "필요 없음"
    text = "".join(variables(known, posting).values())
    assert "6000" not in text and known.salary.level not in text


# ── 나온 것: 질문 목록 ──────────────────────────────────


async def test_drafter_returns_the_questions_that_match_the_result():
    result = await evaluated(*OPEN_RESUME)
    questions = await drafter().write(result, s.bundle().posting)
    assert problems(questions, result) == []
    assert [(q.source, q.criterion_id) for q in questions] == [
        ("검토 필요", "C2"),
        ("unknown", "C3"),
        ("희망 기본급", None),
        ("문화 가치", None),
    ]


def _edit(drop=None, **more):
    """by_status 의 질문지에서 한 군데만 고친 가짜 모델."""

    def answer(schema, messages):
        sheet = by_status(schema, messages)
        kept = [q for q in sheet.questions if q.criterion_id != drop or drop is None]
        if more:
            kept[-1] = kept[-1].model_copy(update=more)
        return schema(questions=kept)

    return answer


@pytest.mark.parametrize(
    ("resume", "answer", "problem"),
    [
        (OPEN_RESUME, _edit(evidence_ids=["F99"]), "장부에 없는 사실 ID"),
        (OPEN_RESUME, _edit(drop="C3"), "C3: 상태가 unknown 인데 질문이 없다"),
        (
            OPEN_RESUME,
            _edit(source="unknown", criterion_id="C1"),
            "상태가 unknown 인 기준의 질문이 아니다",
        ),
        (s.STRONG, _edit(source="희망 기본급"), "희망 기본급 확인이 필요하지 않다"),
    ],
)
async def test_drafter_rejects_a_sheet_that_does_not_match_the_result(
    resume, answer, problem
):
    result = await evaluated(*resume)
    with pytest.raises(ValueError, match=problem) as error:
        await drafter(answer).write(result, s.bundle().posting)
    assert "합성" not in str(error.value)


# ── 배치 그래프의 질문 자리에 꽂는다 ────────────────────


async def test_drafter_fills_the_batch_graph_and_the_questions_reach_the_card():
    world = s.World()
    world.documents.files["A-resume"] = s.document(*OPEN_RESUME)
    world.tech.yield_on_review = False
    world.questions = drafter()
    graph = build_batch_graph(world.deps(), s.SETTINGS, checkpointer=s.memory_saver())

    out = await start_batch(
        graph, s.bundle(), "b1", [s.application("A")], max_concurrency=1
    )

    assert [q.source for q in out["questions"]["A"]] == [
        "검토 필요",
        "unknown",
        "희망 기본급",
        "문화 가치",
    ]
    page = world.gateway.by_app("A")
    assert page["card"].questions == out["questions"]["A"]
    assert "합성 질문 C3" in page["markdown"] and "합성 문화 질문" in page["markdown"]
