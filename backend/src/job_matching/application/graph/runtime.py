"""What the graph is built with: collaborators (ports) and operational settings.

Operational values (retries, re-calls, model name) are injected, never chosen
here; the values themselves are still to be agreed (architecture guide §7).
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from pydantic import ValidationError

from job_matching.application.contracts import (
    CardPublisher,
    ConflictReviewer,
    DocumentParser,
    DocumentSource,
    EvaluatorAgent,
    EvidenceExtractor,
    PIIMasker,
    QuestionWriter,
)
from job_matching.application.graph.exploration import GraphExploration
from job_matching.application.ports import SalaryReference
from job_matching.domain.state import Evaluator


@dataclass(frozen=True)
class Retry:
    """How often to try one external call. ``attempts`` counts every try."""

    attempts: int
    backoff_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.attempts < 1 or self.backoff_seconds < 0:
            raise ValueError(
                "Retry needs at least one attempt and a non-negative backoff"
            )


@dataclass(frozen=True)
class GraphSettings:
    io_retry: Retry  # Drive, parser, masker, salary reference, card publisher
    llm_retry: Retry  # extractor, evaluators, reviewers, question writer
    output_fix_attempts: int  # re-calls after a ledger or output check failure
    model_name: str  # recorded in each EvaluationResult

    def __post_init__(self) -> None:
        if self.output_fix_attempts < 0 or not self.model_name:
            raise ValueError("output_fix_attempts >= 0 and a model name are required")


@dataclass(frozen=True)
class GraphDeps:
    documents: DocumentSource
    parser: DocumentParser
    masker: PIIMasker
    extractor: EvidenceExtractor
    evaluators: Mapping[Evaluator, EvaluatorAgent]
    reviewer: ConflictReviewer
    salary: SalaryReference
    questions: QuestionWriter
    publisher: CardPublisher
    sleep: Callable[[float], Awaitable[None]] = field(default=asyncio.sleep)
    # Deep Agent evidence exploration. None (default): not connected, and the
    # consensus subgraph is built exactly as without it. Only wiring builds one.
    exploration: GraphExploration | None = None

    def __post_init__(self) -> None:
        if set(self.evaluators) != {"Tech Lead", "HR Agent"}:
            raise ValueError("Both evaluators, Tech Lead and HR Agent, are required")


class RetryExhausted(Exception):
    """Every attempt failed. Carries only the attempt count and error type."""

    def __init__(self, attempts: int, error: BaseException) -> None:
        self.attempts = attempts
        self.error_type = type(error).__name__
        super().__init__(f"{attempts} attempt(s) failed ({self.error_type})")


async def call[T](
    retry: Retry,
    sleep: Callable[[float], Awaitable[None]],
    fn: Callable[..., Awaitable[T]],
    *args: object,
    **kwargs: object,
) -> tuple[T, int]:
    """Call ``fn`` up to ``retry.attempts`` times; return the value and tries used."""
    for attempt in range(1, retry.attempts + 1):
        try:
            return await fn(*args, **kwargs), attempt
        except Exception as error:
            if attempt == retry.attempts:
                raise RetryExhausted(attempt, error) from None
            if retry.backoff_seconds:
                await sleep(retry.backoff_seconds * attempt)
    raise AssertionError("unreachable")  # pragma: no cover


def safe_errors(error: ValidationError) -> list[str]:
    """Validation messages without input values — State text must not leak."""
    return [e["msg"] for e in error.errors(include_input=False, include_url=False)]
