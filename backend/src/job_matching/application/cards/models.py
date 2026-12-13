"""Card publishing models (lab/docs/notion-card-design.md §6, v3).

Card and SelectionResult are the domain's and are reused as they are; these
models only carry what publishing adds around a Card. Field names are the
proposal for the ports.py PR (reviewed by both owners).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from job_matching.domain.state import Card

CardAction = Literal["created", "updated", "unchanged"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CardPublishRequest(_Model):
    card: Card
    markdown: str  # render_card(card)
    content_hash: str  # hash of ``markdown``; the only update signal (§6)


class CardPublishResult(_Model):
    page_id: str
    page_url: str
    action: CardAction
    content_hash: str


class CardPage(_Model):
    """A card page as found in the database (batch ID + application ID)."""

    page_id: str
    url: str
    application_id: str
    content_hash: str  # 자동 내용 해시; empty until the body is fully written
    selected: bool  # 현재 선별


class SelectionSyncRequest(_Model):
    batch_id: str
    selected: list[str]  # application IDs selected now (SelectionResult.selected)


class SelectionChange(_Model):
    application_id: str
    selected: bool


class SelectionSyncResult(_Model):
    changed: list[SelectionChange] = []
