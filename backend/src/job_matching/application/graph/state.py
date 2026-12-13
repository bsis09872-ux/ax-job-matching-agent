"""Graph-internal State keys, layered on the shared State in domain/state.py.

The shared ApplicantState and BatchState stay as the design owner wrote them;
keys only the graph needs live in these subclasses. Raw files and unmasked text
never become State: they exist only inside the intake node.
"""

import operator
from typing import Annotated

from job_matching.application.cards.models import CardPublishRequest
from job_matching.application.contracts import ConflictReview
from job_matching.application.graph.exploration import ExplorationRecord
from job_matching.application.models.salary import SalaryRetry
from job_matching.domain.state import (
    CHECKPOINT_TYPES as DOMAIN_CHECKPOINT_TYPES,
)
from job_matching.domain.state import (
    ApplicantState,
    BatchState,
    CriterionId,
)


class ApplicantGraphState(ApplicantState, total=False):
    # Criteria re-entering consensus after a portfolio supplement; empty otherwise.
    focus: list[CriterionId]
    salary_retry: SalaryRetry  # attempts and inputs of a lookup that was tried
    # Only with Deep Agent exploration connected (GraphDeps.exploration):
    # this round's Screening/Chair notes, handed from review to the re-grade,
    conflict_reviews: list[ConflictReview]
    # and every exploration decision of this applicant. Append-only by
    # construction (the explore node writes the old list plus its records), so
    # a resumed run keeps counting. Plain keys, not reducers: a run without
    # exploration leaves no trace of either in State or checkpoints.
    explorations: list[ExplorationRecord]


class BatchGraphState(BatchState, total=False):
    # Policy content hashes recorded at start; resuming under others is refused.
    policy_versions: dict[str, str]
    salary_retries: Annotated[dict[str, SalaryRetry], operator.or_]
    # Increases when publishable state changes (ranking, salary refresh); card
    # publishing refuses requests older than what a card already shows.


# Types the checkpointer may restore: the shared State's list plus the graph's own.
CHECKPOINT_TYPES = [
    *DOMAIN_CHECKPOINT_TYPES,
    *(
        (m.__module__, m.__name__)
        for m in (
            SalaryRetry,
            CardPublishRequest,  # Send payload of the publish step
            ConflictReview,
            ExplorationRecord,
        )
    ),
]
