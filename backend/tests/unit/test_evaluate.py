"""The real evaluation CLI end to end, with doubles only at the external edges.

Real: masking, extraction / evaluator / reviewer / question code, the graph, the
card publishing rules and the local card folder. Doubles: Drive, the KorDoc
engine, the OpenAI model, Langfuse prompts and the salary MCP server.
"""

import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from job_matching import evaluate, wiring
from job_matching.application.evidence import ExtractionAnswer
from job_matching.application.graph.judges import Answer, HRAnswer
from job_matching.application.graph.questions import Sheet
from job_matching.application.ports import Prompt
from job_matching.domain.state import SalaryCheck

FIXTURES = Path(__file__).parents[1] / "fixtures" / "policy"
NAME, OTHER, PHONE = "가나다", "라마바", "010-0000-0000"
FILLER = "합성 이력서 문장입니다. 실제 지원자와 무관합니다."

# Each prompt shows the model only what the double needs.
TEMPLATES = {
    "p-extraction": "{{document}}",
    "p-tech": "{{grade_now}}\n{{facts}}",
    "p-hr": "{{grade_now}}\n{{facts}}",
    "p-screening": "{{facts}}",
    "p-chair": "{{facts}}",
    "p-questions": "{{criteria}}",
}
PROMPT_ENV = {
    "JOB_MATCHING_PROMPT_EXTRACTION": "p-extraction",
    "JOB_MATCHING_PROMPT_TECH_LEAD": "p-tech",
    "JOB_MATCHING_PROMPT_HR_AGENT": "p-hr",
    "JOB_MATCHING_PROMPT_SCREENING": "p-screening",
    "JOB_MATCHING_PROMPT_CHAIR": "p-chair",
    "JOB_MATCHING_PROMPT_QUESTIONS": "p-questions",
}


def resume(name: str, *lines: str) -> bytes:
    body = [f"{name} 이력서", f"연락처 {PHONE}", *lines, FILLER, FILLER]
    return "\n".join(body).encode()


FILES = {
    "drive-a": resume(
        NAME,
        "C1 고객 현장 배포 4건",
        "C2 장애 대응 리드",
        "C3 API 설계",
        "C4 데이터 파이프라인",
        "C5 팀 회고 운영",
        "연차 6",
        "희망 기본급 6000",
    ),
    "drive-b": resume(
        OTHER,
        "C1 사내 도구 개발",
        "C2 운영 자동화",
        "C3 테스트 체계",
        "C5 멘토링",
        "연차 3",
        "희망 총보상 7000",
    ),
}


class Prompts:
    def get(self, name: str) -> Prompt:
        return Prompt(name=name, version=1, template=TEMPLATES[name])


class Model:
    """Chat model double: answers by schema from what the prompt showed."""

    def __init__(self):
        self.seen: list[str] = []

    def with_structured_output(self, schema):
        return _Bound(self, schema)


class _Bound:
    def __init__(self, model, schema):
        self.model, self.schema = model, schema

    async def ainvoke(self, messages):
        text = messages[0]["content"]
        self.model.seen.append(text)
        if self.schema is ExtractionAnswer:
            return _extract(text)
        if self.schema in (Answer, HRAnswer):
            return _grade(text)
        if self.schema is Sheet:
            return {
                "questions": [
                    {
                        "interview": "직무",
                        "source": "unknown",
                        "criterion_id": c,
                        "text": "보완 질문",
                    }
                    for c in re.findall(r"(C\d) \S+ · unknown", text)
                ]
            }
        raise AssertionError(f"unexpected schema {self.schema}")


def _extract(text: str) -> dict:
    facts, pay, years = [], {}, None
    for line in text.splitlines():
        if m := re.match(r"^(C[1-5]) ", line):
            facts.append(
                {
                    "kind": "프로젝트",
                    "claim": line,
                    "quote": line,
                    "links": [m.group(1)],
                }
            )
        elif line.startswith("연차 "):
            years = float(line.split()[1])
        elif m := re.match(r"^희망 (기본급|총보상) (\d+)$", line):
            facts.append({"kind": "희망 연봉", "claim": line, "quote": line})
            pay = {"amount": int(m.group(2)), "basis": m.group(1), "fact": len(facts)}
    return {"facts": facts, "years_of_exp": years, "desired_pay": pay}


def _grade(text: str) -> dict:
    now = text.splitlines()[0]
    by_criterion = dict(
        (m.group(2), m.group(1))
        for m in re.finditer(r"(F\d+) · \S+ · \S+ · 기준 (C\d)", text)
    )
    evals = []
    for c in re.findall(r"C\d", now):
        fact = by_criterion.get(c)
        evals.append(
            {
                "criterion_id": c,
                "grade": 3 if fact else None,
                "evidence_ids": [fact] if fact else [],
                "rationale": "근거 확인" if fact else "근거 없음",
            }
        )
    return {"evals": evals}


class Parser:
    def __init__(self):
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def parse(self, data: bytes, *, kind) -> str:
        return data.decode()


class Documents:
    async def fetch(self, ref: str) -> bytes:
        return FILES[ref]


class Salary:
    async def salary_band(self, years: float, base_pay: int) -> SalaryCheck:
        return SalaryCheck(level="L3", low=5000, high=7000, over_pct=0.0)


@pytest.fixture
def edges(monkeypatch):
    for k, v in {
        **PROMPT_ENV,
        "JOB_MATCHING_POLICY_DIR": str(FIXTURES),
        "JOB_MATCHING_CHECKPOINTER": "memory",
        "JOB_MATCHING_LLM_PROVIDER": "openai",
        "JOB_MATCHING_LLM_MODEL": "gpt-6-luna",
        "JOB_MATCHING_LLM_REASONING_EFFORT": "medium",
        "OPENAI_API_KEY": "sk-test-not-real",
    }.items():
        monkeypatch.setenv(k, v)
    model, parser, opened = Model(), Parser(), []

    @asynccontextmanager
    async def drive(*, api_fallback, approver=None):
        opened.append(api_fallback)
        yield Documents()

    monkeypatch.setattr(wiring, "open_drive_document_source", drive)
    monkeypatch.setattr(wiring, "build_kordoc_parser", lambda settings: parser)
    monkeypatch.setattr(wiring, "build_chat_model", lambda llm: model)
    monkeypatch.setattr(wiring, "build_prompt_provider", lambda settings: Prompts())
    monkeypatch.setattr(wiring, "build_salary_reference", lambda s: Salary())
    return model, parser, opened


def applications_file(tmp_path: Path) -> Path:
    path = tmp_path / "applications.yaml"
    path.write_text(
        "applications:\n"
        f"  - {{id: A, name: {NAME}, track: 경력, resume_ref: drive-a}}\n"
        f"  - {{id: B, name: {OTHER}, track: 경력, resume_ref: drive-b}}\n",
        encoding="utf-8",
    )
    return path


RUN = ["--io-retries", "1", "--llm-retries", "1", "--output-fix-attempts", "1"]


def test_real_path_runs_end_to_end_without_leaking_personal_data(edges, tmp_path):
    model, parser, opened = edges
    out, cards = tmp_path / "report.json", tmp_path / "cards"
    argv = [
        "run",
        "--batch-id",
        "t1",
        "--applications",
        str(applications_file(tmp_path)),
        "--cards-dir",
        str(cards),
        "--out",
        str(out),
        "--api-fallback",
        *RUN,
    ]
    assert evaluate.main(argv, env_file=None) == 0

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["synthetic"] is False
    by_id = {a["application_id"]: a for a in report["applicants"]}
    assert by_id["A"]["score"]["value"] is not None and not by_id["A"]["issues"]
    assert by_id["B"]["score"]["unknown"] == ["C4"]  # left Unknown, not 0
    assert by_id["A"]["salary_status"] == "success"
    assert by_id["B"]["salary_status"] == "not_applicable"  # 총보상
    selected = [a for a in report["applicants"] if a["status"] == "selected"]
    assert selected and all(a["card_url"].startswith("file:") for a in selected)
    assert (cards / "cards.json").is_file()
    assert opened == [True] and parser.closed

    # The model never saw a name or a phone number.
    sent = "\n".join(model.seen)
    assert (
        NAME not in sent
        and OTHER not in sent
        and PHONE not in sent
        and "[이름]" in sent
    )
    # No phone number anywhere; salary as level and status only (no band amounts).
    assert PHONE not in out.read_text(encoding="utf-8")
    assert all("salary" not in a for a in report["applicants"])


def test_run_needs_retry_values_and_a_cards_folder(edges, tmp_path, capsys):
    apps = str(applications_file(tmp_path))
    assert (
        evaluate.main(
            ["run", "--applications", apps, "--cards-dir", str(tmp_path)], env_file=None
        )
        == 1
    )
    assert "--io-retries" in capsys.readouterr().err
    assert evaluate.main(["run", "--applications", apps, *RUN], env_file=None) == 1
    assert "--cards-dir" in capsys.readouterr().err
    assert evaluate.main(["run", *RUN], env_file=None) == 2
    assert evaluate.main(["show"], env_file=None) == 2


def test_missing_settings_stop_before_any_external_call(
    edges, tmp_path, monkeypatch, capsys
):
    model, parser, opened = edges
    monkeypatch.delenv("JOB_MATCHING_PROMPT_EXTRACTION")
    argv = [
        "run",
        "--applications",
        str(applications_file(tmp_path)),
        "--cards-dir",
        str(tmp_path / "c"),
        *RUN,
    ]
    assert evaluate.main(argv, env_file=None) == 1
    assert "JOB_MATCHING_PROMPT_EXTRACTION" in capsys.readouterr().err
    assert opened == [] and model.seen == []


def test_enabled_deep_agent_stops_before_any_external_call(
    edges, tmp_path, monkeypatch, capsys
):
    model, parser, opened = edges
    monkeypatch.setenv("JOB_MATCHING_DEEP_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_MATCHING_PROMPT_EXPLORER", "fake-explorer")
    argv = [
        "run",
        "--applications",
        str(applications_file(tmp_path)),
        "--cards-dir",
        str(tmp_path / "c"),
        *RUN,
    ]
    assert evaluate.main(argv, env_file=None) == 1
    err = capsys.readouterr().err
    assert "JOB_MATCHING_DEEP_AGENT_ENABLED" in err and "exploration settings" in err
    assert opened == [] and model.seen == []


def test_unregistered_prompt_stops_before_any_document_is_opened(
    edges, tmp_path, monkeypatch, capsys
):
    from job_matching.shared.errors import PromptUnavailable

    model, parser, opened = edges
    missing = PROMPT_ENV["JOB_MATCHING_PROMPT_EXTRACTION"]

    class Unregistered(Prompts):
        def get(self, name: str) -> Prompt:
            if name == missing:
                raise PromptUnavailable(f"Prompt {name!r} could not be fetched")
            return super().get(name)

    monkeypatch.setattr(wiring, "build_prompt_provider", lambda s: Unregistered())
    argv = [
        "run",
        "--applications",
        str(applications_file(tmp_path)),
        "--cards-dir",
        str(tmp_path / "c"),
        *RUN,
    ]
    assert evaluate.main(argv, env_file=None) == 1
    err = capsys.readouterr().err
    assert "JOB_MATCHING_PROMPT_EXTRACTION" in err and "not available" in err
    assert opened == [] and model.seen == []


def test_notion_publisher_is_used_only_when_asked_and_needs_no_cards_folder(
    edges, tmp_path, monkeypatch
):
    from job_matching.application.cards.publishing import CardPublishingService
    from job_matching.infrastructure.cards.local_files import LocalFileCardGateway

    asked = []

    def notion(settings):
        asked.append(settings)
        return CardPublishingService(LocalFileCardGateway(tmp_path / "notion"))

    monkeypatch.setattr(wiring, "build_card_publisher", notion)
    apps = str(applications_file(tmp_path))
    local = ["run", "--applications", apps, "--cards-dir", str(tmp_path / "c")]
    assert evaluate.main([*local, "--batch-id", "l1", *RUN], env_file=None) == 0
    assert asked == []  # default stays local
    argv = ["run", "--applications", apps, "--publisher", "notion", "--batch-id", "n1"]
    assert evaluate.main([*argv, *RUN], env_file=None) == 0
    assert len(asked) == 1 and (tmp_path / "notion" / "cards.json").is_file()


def test_applications_file_errors_name_fields_not_values(tmp_path):
    from job_matching.shared.errors import ConfigurationError

    path = tmp_path / "a.yaml"
    path.write_text(
        "applications:\n  - {id: A, name: 가나다, track: 인턴, resume_ref: x}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError) as e:
        evaluate.load_applications(path)
    assert "track" in str(e.value) and "가나다" not in str(e.value)
    path.write_text(
        "applications:\n  - {id: A, name: x, track: 경력, resume_ref: r}\n"
        "  - {id: A, name: y, track: 경력, resume_ref: s}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="unique"):
        evaluate.load_applications(path)
    path.write_text("applications: []\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        evaluate.load_applications(path)


def test_show_reads_a_stored_batch_only(edges, tmp_path, capsys):
    assert evaluate.main(["show", "--batch-id", "missing"], env_file=None) == 1
    assert "does not exist" in capsys.readouterr().err
