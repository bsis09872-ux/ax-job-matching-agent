"""Deterministic stand-ins for the collaborators that do not exist yet.

LOCAL DEMO ONLY. Nothing here reads a real document, calls a model or writes
to Notion, and nothing here is an evaluation: grades come from directive lines
in synthetic documents. wiring never imports this package
(backend/tests/test_architecture.py checks it).

Synthetic documents are UTF-8 text whose lines steer the stand-ins:

    C1 3 <text>             fact linked to C1, grade 3 for its owner
    이의 C2 사실 2 <text>    fact linked to C2; the non-owner challenges it
    이의 C2 사실 2 고수 <text>  same, but the owner keeps its grade after review,
                            so the conflict stays open ("검토 필요")
    연차 5                   years of experience
    희망 기본급 6000          desired base pay (만원)
    희망 총보상 8000          desired total pay (not compared to the band)
    anything else           filler

Each stand-in satisfies one contract in application/contracts.py or ports.py,
so a real adapter replaces it field by field in GraphDeps (see demo/__init__.py).
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from job_matching.application.cards.models import (
    CardPage,
    CardPublishRequest,
)
from job_matching.application.contracts import (
    ConflictReview,
    EvaluationRequest,
    Extraction,
    ExtractionRequest,
)
from job_matching.domain.state import (
    Challenge,
    CriterionEval,
    EvaluatorOutput,
    Fact,
    PayAsk,
    Question,
    Risk,
    SalaryCheck,
)

DEMO_PHONE = "010-0000-0000"  # synthetic; the masker must remove it before State
_GRADE = re.compile(r"^(C[1-5]) ([1-4]) ")
_CHALLENGE = re.compile(r"^이의 (C[1-5]) (사실|해석) ([1-4]) ")
_HOLD = re.compile(r"^이의 C[1-5] (사실|해석) [1-4] 고수 ")
SALARY_FAILS_AT_YEARS = 13.0  # synthetic trigger: the demo salary lookup fails


@dataclass
class DemoDocuments:
    """DocumentSource over in-memory synthetic files (ref -> bytes)."""

    files: dict[str, bytes]

    async def fetch(self, ref: str) -> bytes:
        return self.files[ref]


class DemoParser:
    """DocumentParser for synthetic text documents (not PDFs)."""

    async def parse(self, data: bytes, *, kind) -> str:
        return data.decode("utf-8")


class DemoMasker:
    """PIIMasker that removes the synthetic phone number."""

    async def mask(self, text: str, *, kind, applicant_name: str) -> str:
        return text.replace(DEMO_PHONE, "[연락처]")


class DemoExtractor:
    """EvidenceExtractor that turns directive lines into facts, quoting them verbatim."""

    async def extract(self, request: ExtractionRequest) -> Extraction:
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
            elif line.startswith("희망 총보상 "):
                pay = PayAsk(amount=int(line.split()[2]), basis="총보상")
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
        return Extraction(facts=facts, years_of_exp=years, desired_pay=pay)


def _hint(fact: Fact) -> tuple[str, int | None, tuple[str, int] | None]:
    if m := _GRADE.match(fact.claim):
        return m.group(1), int(m.group(2)), None
    if m := _CHALLENGE.match(fact.claim):
        return m.group(1), None, (m.group(2), int(m.group(3)))
    return "", None, None


@dataclass
class DemoEvaluator:
    """EvaluatorAgent that grades owned criteria from the directive lines.

    After a conflict review the owner adopts the challenger's proposed grade,
    unless the challenge line says 고수 (then the conflict is left unresolved).
    """

    who: str

    async def evaluate(self, request: EvaluationRequest) -> EvaluatorOutput:
        facts = request.ledger.facts
        targets = request.focus or request.owned
        evals = []
        for c in request.owned:
            if c not in targets:
                continue
            linked = [f for f in facts if c in f.links]
            grades = [g for f in linked if (g := _hint(f)[1]) is not None]
            grade = max(grades) if grades else None
            if any(r.criterion_id == c for r in request.reviews):
                proposed = [
                    p[1]
                    for f in linked
                    if (p := _hint(f)[2]) is not None and not _HOLD.match(f.claim)
                ]
                grade = proposed[0] if proposed else grade
            evals.append(
                CriterionEval(
                    criterion_id=c,
                    grade=grade,
                    evidence_ids=[f.id for f in linked],
                    rationale="합성 근거 (데모)" if linked else "근거 없음",
                )
            )
        challenges = [
            Challenge(
                criterion_id=c,
                about=about,
                claim="합성 이의 (데모)",
                evidence_ids=[f.id],
                proposed_grade=proposed,
            )
            for f in facts
            for c, _, ch in [_hint(f)]
            if ch and c not in request.owned and c in (request.focus or [c])
            for about, proposed in [ch]
        ]
        risks = (
            [
                Risk(
                    kind="잦은 이직",
                    evidence_ids=[facts[0].id],
                    question="합성 질문 (데모)",
                )
            ]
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


class DemoReviewer:
    """ConflictReviewer that hands the owner a fixed synthetic note."""

    async def review(self, disagreement, ledger) -> ConflictReview:
        return ConflictReview(
            criterion_id=disagreement.criterion_id,
            kind=disagreement.kind,
            note="합성 검토 메모 (데모)",
            evidence_ids=disagreement.evidence_ids,
        )


class DemoSalary:
    """SalaryReference with an invented band. Not the salary-band policy."""

    async def salary_band(self, years: float, base_pay: int) -> SalaryCheck:
        if years == SALARY_FAILS_AT_YEARS:
            raise ConnectionError("demo salary lookup unavailable")
        level = "L2" if years < 3 else "L3" if years < 7 else "L4"
        low, high = {"L2": (4000, 5000), "L3": (5000, 7000), "L4": (7000, 9000)}[level]
        over = max(0.0, round((base_pay - high) / high * 100, 1))
        return SalaryCheck(level=level, low=low, high=high, over_pct=over)


class DemoQuestions:
    """QuestionWriter with one fixed synthetic question per selected applicant."""

    async def write(self, result, posting) -> list[Question]:
        return [
            Question(interview="직무", source="unknown", text="합성 면접 질문 (데모)")
        ]


@dataclass
class InMemoryCardGateway:
    """CardGateway kept in memory, standing in for the Notion database.

    The real publishing rules (CardPublishingService) run on top of it; only
    the database is replaced. Pages live as long as the process.
    """

    pages: dict[str, dict] = field(default_factory=dict)

    def _card(self, page: dict) -> CardPage:
        return CardPage(
            page_id=page["id"],
            url=page["url"],
            application_id=page["app"],
            content_hash=page["hash"],
            selected=page["selected"],
        )

    async def find(self, batch_id: str, application_id: str) -> CardPage | None:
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

    async def create(self, request: CardPublishRequest) -> CardPage:
        page_id = f"demo-{len(self.pages) + 1:04d}"
        self.pages[page_id] = {
            "id": page_id,
            "url": f"local://demo-cards/{page_id}",
            "batch": request.card.batch_id,
            "app": request.card.application.id,
            "hr_decision": "미검토",
        }
        return self._write(page_id, request)

    async def update(self, page_id: str, request: CardPublishRequest) -> CardPage:
        return self._write(page_id, request)

    async def set_selection(self, page_id: str, *, selected: bool) -> None:
        self.pages[page_id]["selected"] = selected

    def _write(self, page_id: str, request: CardPublishRequest) -> CardPage:
        self.pages[page_id] |= {
            "selected": True,
            "markdown": request.markdown,
            "hash": request.content_hash,
            "updated": datetime.now(UTC),
        }
        return self._card(self.pages[page_id])
