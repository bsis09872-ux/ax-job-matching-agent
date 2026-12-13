"""Card publishing rules (lab/docs/notion-card-design.md §6, v3) — no LLM.

    no card for batch ID + application ID → create (HR decision 미검토)
    same body hash, 현재 선별 on            → unchanged (no write)
    body hash differs (or 현재 선별 off)    → rewrite body and automatic properties
    deselected                            → page kept, 현재 선별 off (reconcile)
    selected again                        → same page, 현재 선별 on, hash compared

The body hash is the only update signal: rank, scope, selection policy
version and the evaluation are all printed in the body. Versions and request
order are not compared, and there is no publishing record table: the card
itself is looked up before every write, which also recovers a lost create
response. A card's hash property is written last (infrastructure), so a write
that failed half-way leaves a hash that does not match and the next publish
rewrites the card. Duplicate cards are reported by the gateway, never deleted.
One batch run at a time per batch (use_cases.batch); concurrent re-selections
of one batch are out of scope (§6).
"""

import hashlib

from job_matching.application.card import render_card
from job_matching.application.cards.models import (
    CardPublishRequest,
    CardPublishResult,
    SelectionChange,
    SelectionSyncRequest,
    SelectionSyncResult,
)
from job_matching.application.contracts import CardGateway
from job_matching.domain.state import Card


def content_hash(markdown: str) -> str:
    """Hash of the card body. The common renderer is deterministic per Card."""
    return "sha256:" + hashlib.sha256(markdown.encode()).hexdigest()


def prepare_request(card: Card) -> CardPublishRequest:
    markdown = render_card(card)
    return CardPublishRequest(
        card=card, markdown=markdown, content_hash=content_hash(markdown)
    )


class CardPublishingService:
    """Implements CardPublisher on a CardGateway."""

    def __init__(self, gateway: CardGateway) -> None:
        self._gateway = gateway

    async def publish(self, request: CardPublishRequest) -> CardPublishResult:
        card = request.card
        page = await self._gateway.find(card.batch_id, card.application.id)
        if page is None:
            page, action = await self._gateway.create(request), "created"
        elif page.content_hash == request.content_hash and page.selected:
            action = "unchanged"
        else:
            page, action = await self._gateway.update(page.page_id, request), "updated"
        return CardPublishResult(
            page_id=page.page_id,
            page_url=page.url,
            action=action,
            content_hash=request.content_hash,
        )

    async def reconcile_selection(
        self, request: SelectionSyncRequest
    ) -> SelectionSyncResult:
        """Make 현재 선별 match the selection on this batch's cards.

        Deselected cards stay (HR history); a selected card is published
        before this runs, which turns its flag on.
        """
        selected = set(request.selected)
        changed: list[SelectionChange] = []
        for page in await self._gateway.list_batch(request.batch_id):
            want = page.application_id in selected
            if page.selected == want:
                continue
            await self._gateway.set_selection(page.page_id, selected=want)
            changed.append(
                SelectionChange(application_id=page.application_id, selected=want)
            )
        return SelectionSyncResult(changed=changed)


__all__ = ["CardPublishingService", "content_hash", "prepare_request"]
