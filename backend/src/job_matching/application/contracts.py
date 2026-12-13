"""Draft contracts for graph collaborators that are not agreed yet.

These protocols let the graph run end to end with mocks. None of them is final:
each moves to application/ports.py (reviewed by both owners) once its shape is
agreed, and may change on the way. Until then only the graph, the Notion card
adapter (not wired) and tests use them.

Status (see guides/architecture-guide.md §7):
- DocumentSource: Drive MCP adapter exists; contract shape is a proposal.
- DocumentParser: KorDoc integration pending (Document.text format undecided).
- PIIMasker: masking method undecided.
- EvidenceExtractor: fact extraction node (WBS 3.2), prompt owner undecided.
- EvaluatorAgent: evaluation nodes (WBS 3.3, 영민), request fields proposed here.
- ConflictReviewer: Screening / Chair nodes (WBS 3.7), owner undecided.
- QuestionWriter: interview questions (WBS 3.10), owner undecided.
- CardRenderer: common card Markdown (영민); application/cards/interim.py stands in.
- CardPublisher / CardGateway / PublishRecordStore: card publishing
  (notion-card-design-v2 §6), pending the card agreement.
"""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from job_matching.application.cards.models import (
    CardPublishRequest,
    CardPublishResult,
    PageRef,
    PublishRecord,
    SelectionSyncRequest,
    SelectionSyncResult,
)
from job_matching.domain.state import (
    Card,
    CriterionId,
    Disagreement,
    DocKind,
    Document,
    EvaluationResult,
    Evaluator,
    EvaluatorOutput,
    Fact,
    Ledger,
    PayAsk,
    Posting,
    Question,
    Track,
)


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ── documents ────────────────────────────────────────────


class DocumentSource(Protocol):
    """Original file bytes for a reference such as a Drive file ID."""

    async def fetch(self, ref: str) -> bytes: ...


class DocumentParser(Protocol):
    """Text of one document. The output format (plain text vs. markdown with
    page structure) is decided with the KorDoc integration."""

    async def parse(self, data: bytes, *, kind: DocKind) -> str: ...


class PIIMasker(Protocol):
    """Text with personal information masked. Only masked text enters State."""

    async def mask(self, text: str, *, kind: DocKind) -> str: ...


# ── evidence extraction ─────────────────────────────────


class ExtractionRequest(_Contract):
    application_id: str
    document: Document  # masked
    posting: Posting
    known_fact_ids: list[str] = []  # already used; new facts must not reuse them
    feedback: list[str] = []  # ledger check failures from the previous attempt


class Extraction(_Contract):
    facts: list[Fact]
    years_of_exp: float | None = Field(default=None, ge=0)
    desired_pay: PayAsk = PayAsk()


class EvidenceExtractor(Protocol):
    async def extract(self, request: ExtractionRequest) -> Extraction: ...


# ── evaluation and consensus ────────────────────────────


class ConflictReview(_Contract):
    """Screening (fact conflict: recheck the source) or Chair (interpretation
    conflict: state the issue) note handed to the owner for re-evaluation."""

    criterion_id: CriterionId
    kind: Literal["사실 충돌", "해석 충돌"]
    note: str
    evidence_ids: list[str] = []


class ConflictReviewer(Protocol):
    async def review(
        self, disagreement: Disagreement, ledger: Ledger
    ) -> ConflictReview: ...


class EvaluationRequest(_Contract):
    """Everything one evaluator sees. The other evaluator's grades are absent."""

    evaluator: Evaluator
    application_id: str
    track: Track
    posting: Posting
    ledger: Ledger
    owned: list[CriterionId]
    round: int = Field(ge=1)
    focus: list[CriterionId] = []  # criteria to (re)grade now; empty = all owned
    previous: EvaluatorOutput | None = None
    issues: list[str] = []  # output_issues() of the previous attempt
    reviews: list[ConflictReview] = []


class EvaluatorAgent(Protocol):
    async def evaluate(self, request: EvaluationRequest) -> EvaluatorOutput: ...


# ── batch outputs ───────────────────────────────────────


class QuestionWriter(Protocol):
    async def write(
        self, result: EvaluationResult, posting: Posting
    ) -> list[Question]: ...


class CardRenderer(Protocol):
    """render_card(Card) → common Markdown (design §5, contract kept with 영민).

    ``version`` changes whenever the output format changes, so cards re-render.
    """

    version: str

    def render(self, card: Card) -> str: ...


class CardPublisher(Protocol):
    """Publish one card and keep the batch's cards in step with the selection."""

    async def publish(self, request: CardPublishRequest) -> CardPublishResult: ...

    async def reconcile_selection(
        self, request: SelectionSyncRequest
    ) -> SelectionSyncResult: ...


class CardGateway(Protocol):
    """The card database itself (Notion). Writes automatic content only.

    Bound to one environment (dev or prod) when built; never sees HR values.
    """

    async def find(self, card_key: str) -> PageRef | None:
        """The page with this card key; an error if more than one exists."""
        ...

    async def create(self, request: CardPublishRequest) -> PageRef: ...

    async def update(self, page_id: str, request: CardPublishRequest) -> PageRef:
        """Rewrite automatic properties and the automatic body region."""
        ...

    async def set_selection(
        self, page_id: str, *, selected: bool, selection_version: str
    ) -> None: ...


class PublishRecordStore(Protocol):
    """Publishing records, unique per environment and card key (PostgreSQL)."""

    async def get(self, card_key: str) -> PublishRecord | None: ...

    async def replace(self, expected: PublishRecord | None, new: PublishRecord) -> bool:
        """Write ``new`` only if the stored record is still ``expected``."""
        ...

    async def list_batch(self, batch_id: str) -> list[PublishRecord]: ...
