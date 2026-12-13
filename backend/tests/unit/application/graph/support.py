"""Fake ports and synthetic applications for the graph tests.

Synthetic documents are plain UTF-8 "PDF" bytes whose lines steer the fakes:

    C1 3 <text>            fact linked to C1, grade hint 3 for its owner
    이의 C2 사실 2 <text>   fact linked to C2; the non-owner challenges C2
                           (about 사실, proposed grade 2)
    연차 5                  years of experience
    희망 기본급 6000         desired base pay (만원)
    anything else          filler

Every document also carries PHONE, which the masker removes: it must never
appear in State or a checkpoint. All values are fake.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from job_matching.application.cards.models import CardPage
from job_matching.application.cards.publishing import CardPublishingService
from job_matching.application.contracts import (
    ConflictReview,
    EvaluationRequest,
    Extraction,
    ExtractionRequest,
)
from job_matching.application.graph.runtime import GraphDeps, GraphSettings, Retry
from job_matching.application.graph.state import CHECKPOINT_TYPES
from job_matching.application.ports import Prompt
from job_matching.application.use_cases.policies import load_policies
from job_matching.domain.state import (
    Application,
    Challenge,
    CriterionEval,
    Document,
    EvaluatorOutput,
    Fact,
    Ledger,
    PayAsk,
    Question,
    Risk,
    SalaryCheck,
)
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider

FIXTURES = Path(__file__).parents[3] / "fixtures" / "policy"
PHONE = "010-0000-1234"
FILLER = "합성 지원서 문장입니다. 실제 지원자와 무관한 시험용 텍스트를 채웁니다."
_GRADE = re.compile(r"^(C[1-5]) ([1-4]) ")
_CHALLENGE = re.compile(r"^이의 (C[1-5]) (사실|해석) ([1-4]) ")


class Clock:
    """Deterministic clock: each reading is one second later."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 13, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


clock = Clock()


class Crash(BaseException):
    """Escapes every retry and error handler, like a process dying mid-run."""


def bundle():
    return load_policies(FilePolicyProvider(FIXTURES))


def document(*lines: str) -> bytes:
    return "\n".join([*lines, f"연락처 {PHONE}", FILLER, FILLER]).encode()


def application(app_id: str, *, track="경력", portfolio=False) -> Application:
    return Application(
        id=app_id,
        name=f"지원자-{app_id}",
        track=track,
        resume_ref=f"{app_id}-resume",
        portfolio_ref=f"{app_id}-portfolio" if portfolio else None,
    )


STRONG = (
    "C1 4 a",
    "C2 3 b",
    "C3 3 c",
    "C4 2 d",
    "C5 3 e",
    "연차 5",
    "희망 기본급 6000",
)


# ── documents ───────────────────────────────────────────


@dataclass
class Documents:
    files: dict[str, bytes] = field(default_factory=dict)
    fail: dict[str, int] = field(
        default_factory=dict
    )  # ref -> failures left (-1 always)
    crash: set[str] = field(default_factory=set)
    calls: Counter = field(default_factory=Counter)

    async def fetch(self, ref: str) -> bytes:
        self.calls[ref] += 1
        if ref in self.crash:
            raise Crash(ref)
        left = self.fail.get(ref, 0)
        if left:
            self.fail[ref] = left - 1 if left > 0 else left
            raise OSError("drive unavailable")
        return self.files[ref]


class Parser:
    async def parse(self, data: bytes, *, kind) -> str:
        return data.decode()


@dataclass
class Masker:
    seen_raw: int = 0

    async def mask(self, text: str, *, kind, applicant_name: str) -> str:
        self.seen_raw += PHONE in text
        return text.replace(PHONE, "[연락처]")


# ── extraction ──────────────────────────────────────────


@dataclass
class Extractor:
    bad_first: int = 0  # number of calls answered with a quote not in the text
    always_bad: bool = False
    calls: int = 0
    feedback: list[list[str]] = field(default_factory=list)

    async def extract(self, request: ExtractionRequest) -> Extraction:
        self.calls += 1
        self.feedback.append(list(request.feedback))
        doc = request.document
        start = len(request.known_fact_ids)
        facts, years, pay = [], None, PayAsk()
        for line in doc.text.splitlines():
            criterion = None
            if m := _GRADE.match(line):
                criterion = m.group(1)
            elif m := _CHALLENGE.match(line):
                criterion = m.group(1)
            elif line.startswith("연차 "):
                years = float(line.split()[1])
            elif line.startswith("희망 기본급 "):
                pay = PayAsk(amount=int(line.split()[2]), basis="기본급")
            if criterion:
                facts.append(
                    Fact(
                        id=f"F{start + len(facts) + 1}",
                        source=doc.kind,
                        kind="프로젝트",
                        claim=line,
                        quote=line,
                        links=[criterion],
                    )
                )
        if self.always_bad or self.calls <= self.bad_first:
            facts = [
                *facts[:-1],
                facts[-1].model_copy(update={"quote": "원문에 없는 구절"}),
            ]
        return Extraction(facts=facts, years_of_exp=years, desired_pay=pay)


# ── evaluators ──────────────────────────────────────────


def _hint(fact: Fact) -> tuple[str, int | None, tuple | None]:
    if m := _GRADE.match(fact.claim):
        return m.group(1), int(m.group(2)), None
    m = _CHALLENGE.match(fact.claim)
    return m.group(1), None, (m.group(2), int(m.group(3)))


@dataclass
class Evaluator:
    who: str
    yield_on_review: bool = True  # adopt the challenger's grade after a review
    bad_first: int = 0  # outputs that grade a criterion it does not own
    always_bad: bool = False
    fail: int = 0  # exceptions before answering (-1 always)
    calls: int = 0
    requests: list[EvaluationRequest] = field(default_factory=list)

    async def evaluate(self, request: EvaluationRequest) -> EvaluatorOutput:
        self.calls += 1
        self.requests.append(request)
        if self.fail:
            self.fail = self.fail - 1 if self.fail > 0 else self.fail
            raise TimeoutError("llm timeout")
        facts = request.ledger.facts
        targets = request.focus or request.owned
        evals = []
        for c in request.owned:
            if c not in targets:
                continue
            linked = [f for f in facts if c in f.links]
            grades = [g for f in linked if (g := _hint(f)[1]) is not None]
            grade = max(grades) if grades else None
            review = next((r for r in request.reviews if r.criterion_id == c), None)
            if review and self.yield_on_review:
                proposed = [p[1] for f in linked if (p := _hint(f)[2]) is not None]
                grade = proposed[0] if proposed else grade
            evals.append(
                CriterionEval(
                    criterion_id=c,
                    grade=grade,
                    evidence_ids=[f.id for f in linked],
                    rationale="합성 근거" if linked else "근거 없음",
                )
            )
        challenges = [
            Challenge(
                criterion_id=c,
                about=about,
                claim="합성 이의",
                evidence_ids=[f.id],
                proposed_grade=proposed,
            )
            for f in facts
            for c, _, ch in [_hint(f)]
            if ch and c not in request.owned and c in (request.focus or [c])
            for about, proposed in [ch]
        ]
        if self.always_bad or self.calls <= self.bad_first:
            foreign = next(c for c in ("C1", "C5") if c not in request.owned)
            evals.append(CriterionEval(criterion_id=foreign, grade=None))
        risks = (
            [Risk(kind="잦은 이직", evidence_ids=[facts[0].id], question="합성 질문")]
            if self.who == "HR Agent" and facts and not request.focus
            else []
        )
        return EvaluatorOutput(
            evaluator=self.who,
            round=request.round,
            evals=evals,
            challenges=challenges,
            risks=risks,
        )


@dataclass
class Reviewer:
    calls: int = 0

    async def review(self, disagreement, ledger) -> ConflictReview:
        self.calls += 1
        return ConflictReview(
            criterion_id=disagreement.criterion_id,
            kind=disagreement.kind,
            note="합성 검토",
            evidence_ids=disagreement.evidence_ids,
        )


# ── prompts and models (for the LLM-backed collaborators) ─


class Prompts:
    """Fake PromptProvider: one template for every name; records the names asked."""

    def __init__(self, template: str | list, error: Exception | None = None) -> None:
        self.template, self.error, self.asked = template, error, []

    def get(self, name: str) -> Prompt:
        self.asked.append(name)
        if self.error:
            raise self.error
        return Prompt(name=name, version=3, template=self.template)


class Model:
    """Fake chat model: returns whatever ``answer(schema, messages)`` returns."""

    def __init__(self, answer) -> None:
        self.answer, self.schema, self.messages = answer, None, []

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    async def ainvoke(self, messages):
        self.messages.append(messages)
        return self.answer(self.schema, messages)


def ledger(*facts: Fact) -> Ledger:
    """A ledger whose single masked document contains every fact's quote."""
    text = " ".join(f.quote for f in facts) + " " + FILLER * 2
    return Ledger(
        documents=[Document(kind="이력서", text=text, masked=True)],
        facts=list(facts),
        min_text_chars=bundle().evaluation.min_text_chars,
    )


# ── salary, questions, cards ────────────────────────────


@dataclass
class Salary:
    fail: int = 0  # failures before answering (-1 always)
    calls: int = 0

    async def salary_band(self, years: float, base_pay: int) -> SalaryCheck:
        self.calls += 1
        if self.fail:
            self.fail = self.fail - 1 if self.fail > 0 else self.fail
            raise ConnectionError("salary mcp down")
        return SalaryCheck(level="L3", low=5000, high=7000, over_pct=0.0)


@dataclass
class Questions:
    fail: set[str] = field(default_factory=set)
    calls: Counter = field(default_factory=Counter)

    async def write(self, result, posting) -> list[Question]:
        self.calls[result.application_id] += 1
        if result.application_id in self.fail:
            raise TimeoutError("llm timeout")
        return [Question(interview="직무", source="unknown", text="합성 질문")]


@dataclass
class Gateway:
    """Fake card database. Pages keep an HR value that only HR could change.

    Writes follow the real order: an empty hash first, then the body, then the
    hash, so a failure in between leaves a card that does not look current.
    """

    fail: set[str] = field(default_factory=set)  # application IDs whose writes fail
    lose_create: set[str] = field(default_factory=set)  # page made, response lost
    break_body: set[str] = field(default_factory=set)  # body write fails once
    pages: dict[str, dict] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)  # (operation, app ID)

    def _check(self, op: str, app_id: str) -> None:
        self.calls.append((op, app_id))
        if app_id in self.fail:
            raise ConnectionError("notion down")

    def by_app(self, app_id: str) -> dict:
        (page,) = [p for p in self.pages.values() if p["app"] == app_id]
        return page

    @staticmethod
    def _card(page: dict) -> CardPage:
        return CardPage(
            page_id=page["id"],
            url=page["url"],
            application_id=page["app"],
            content_hash=page["hash"],
            selected=page["selected"],
        )

    async def find(self, batch_id: str, application_id: str):
        found = [
            p
            for p in self.pages.values()
            if p["batch"] == batch_id and p["app"] == application_id
        ]
        if len(found) > 1:
            raise RuntimeError("duplicate_cards")
        return self._card(found[0]) if found else None

    async def list_batch(self, batch_id: str) -> list[CardPage]:
        return [self._card(p) for p in self.pages.values() if p["batch"] == batch_id]

    async def create(self, request):
        app_id = request.card.application.id
        self._check("create", app_id)
        page_id = f"{len(self.pages) + 1:032x}"
        self.pages[page_id] = {
            "id": page_id,
            "url": f"https://notion.example/{page_id}",
            "batch": request.card.batch_id,
            "app": app_id,
            "hr_decision": "미검토",
            "hash": "",
            "selected": True,
        }
        self._write(page_id, request)
        if app_id in self.lose_create:
            self.lose_create.discard(app_id)
            raise TimeoutError("response lost")
        return self._card(self.pages[page_id])

    async def update(self, page_id: str, request):
        self._check("update", request.card.application.id)
        self.pages[page_id]["hash"] = ""
        self._write(page_id, request)
        return self._card(self.pages[page_id])

    async def set_selection(self, page_id, *, selected):
        page = self.pages[page_id]
        self._check("select", page["app"])
        page["selected"] = selected

    def _write(self, page_id: str, request) -> None:
        page = self.pages[page_id]
        page |= {"selected": True, "markdown": request.markdown, "card": request.card}
        app_id = request.card.application.id
        if app_id in self.break_body:
            self.break_body.discard(app_id)
            page["markdown"] = page["markdown"][:10]  # half-written body
            raise ConnectionError("body write failed")
        page["hash"] = request.content_hash


@dataclass
class World:
    documents: Documents = field(default_factory=Documents)
    masker: Masker = field(default_factory=Masker)
    extractor: Extractor = field(default_factory=Extractor)
    tech: Evaluator = field(default_factory=lambda: Evaluator("Tech Lead"))
    hr: Evaluator = field(default_factory=lambda: Evaluator("HR Agent"))
    reviewer: Reviewer = field(default_factory=Reviewer)
    salary: Salary = field(default_factory=Salary)
    questions: Questions = field(default_factory=Questions)
    gateway: Gateway = field(default_factory=Gateway)

    def publisher(self) -> CardPublishingService:
        return CardPublishingService(self.gateway)

    def deps(self) -> GraphDeps:
        async def no_sleep(_seconds: float) -> None:
            return None

        return GraphDeps(
            documents=self.documents,
            parser=Parser(),
            masker=self.masker,
            extractor=self.extractor,
            evaluators={"Tech Lead": self.tech, "HR Agent": self.hr},
            reviewer=self.reviewer,
            salary=self.salary,
            questions=self.questions,
            publisher=self.publisher(),
            sleep=no_sleep,
        )


SETTINGS = GraphSettings(
    io_retry=Retry(attempts=2),
    llm_retry=Retry(attempts=2),
    output_fix_attempts=1,
    model_name="fake-model",
)


def serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


def memory_saver() -> InMemorySaver:
    return InMemorySaver(serde=serde())


def stored_bytes(saver: InMemorySaver) -> bytes:
    """Every serialized byte the in-memory saver holds (checkpoints, blobs, writes)."""
    chunks: list[bytes] = []

    def walk(value):
        if isinstance(value, bytes | bytearray):
            chunks.append(bytes(value))
        elif isinstance(value, dict | defaultdict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list | tuple):
            for v in value:
                walk(v)

    walk(saver.storage)
    walk(saver.writes)
    walk(getattr(saver, "blobs", {}))
    return b"".join(chunks)
