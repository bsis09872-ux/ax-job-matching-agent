"""Graph-internal State keys, layered on the shared State in domain/state.py.

The shared ApplicantState and BatchState stay as the design owner wrote them;
keys only the graph needs live in these subclasses. Raw files and unmasked text
never become State: they exist only inside the intake node.
"""

import operator
from typing import Annotated

from job_matching.application.cards.models import CardPublishRequest
from job_matching.application.models.salary import (
    SalaryLookupState,
    SalaryLookupStatus,
)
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
    salary_lookup: SalaryLookupState


class BatchGraphState(BatchState, total=False):
    # Policy content hashes recorded at start; resuming under others is refused.
    policy_versions: dict[str, str]
    salary_lookups: Annotated[dict[str, SalaryLookupState], operator.or_]
    # Increases when publishable state changes (ranking, salary refresh); card
    # publishing refuses requests older than what a card already shows.
    card_revision: int


# Types the checkpointer may restore: the shared State's list plus the graph's own.
CHECKPOINT_TYPES = [
    *DOMAIN_CHECKPOINT_TYPES,
    *(
        (m.__module__, m.__name__)
        for m in (
            SalaryLookupState,
            SalaryLookupStatus,
            CardPublishRequest,  # Send payload of the publish step
        )
    ),
]
