"""Card publishing models (notion-card-design-v2 §6). Draft until agreed.

Card, EvaluationResult and SelectionResult are the domain's and are reused as
they are; these models only carry what publishing adds around a Card.
"""

from datetime import datetime
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from job_matching.domain.state import Card

CardAction = Literal["created", "updated", "unchanged", "stale"]
RecordStatus = Literal["creating", "updating", "published", "failed"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def card_key(batch_id: str, application_id: str) -> str:
    """batch_id + application.id, percent-encoded so no two pairs collide."""
    return f"{quote(batch_id, safe='')}:{quote(application_id, safe='')}"


class CardPublishRequest(_Model):
    card: Card
    markdown: str  # the common renderer's output
    results_version: str
    content_hash: str  # automatic evaluation content; selection compared apart
    selected: bool = True
    # Increases whenever a batch's publishable state changes; an older revision
    # never overwrites a newer one (stale requests are refused).
    revision: int = Field(ge=1)

    @property
    def card_key(self) -> str:
        return card_key(self.card.batch_id, self.card.application.id)


class CardPublishResult(_Model):
    card_key: str
    page_id: str
    page_url: str
    action: CardAction
    content_hash: str
    selection_version: str


class SelectionSyncRequest(_Model):
    batch_id: str
    selection_version: str
    selected: list[str]  # application IDs selected now
    revision: int = Field(ge=1)


class SelectionChange(_Model):
    card_key: str
    application_id: str
    selected: bool


class SelectionSyncResult(_Model):
    changed: list[SelectionChange] = []
    stale: list[str] = []  # card keys a newer revision already wrote


class PageRef(_Model):
    page_id: str
    url: str


class PublishRecord(_Model):
    """One card's publishing record, unique per environment and card key."""

    card_key: str
    batch_id: str
    application_id: str
    status: RecordStatus
    revision: int = Field(ge=1)
    updated_at: datetime
    page_id: str | None = None
    page_url: str | None = None
    content_hash: str | None = None
    selection_version: str | None = None
    selected: bool = False
