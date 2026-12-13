"""Card publishing rules (notion-card-design-v2 §6) — deterministic, no LLM.

    no record                    → create (after a card-key lookup, see below)
    same hash, selection, flag   → unchanged (no Notion call)
    hash or selection changed    → update automatic properties and body
    deselected on re-selection   → page kept, 현재 선별 false   (reconcile_selection)
    re-included                  → same page reused, 현재 선별 true
    older revision than stored   → stale, nothing written

Every record write is a compare-and-set on the stored record, so two workers
never publish the same card at once: the loser gets CardBusy and its step is
retried. A Notion call is not atomic with the record, so:
- a lost create response is recovered by looking the card key up first;
- a crash leaves a creating/updating record that may be taken over after
  ``lease``; a failed call marks the record failed and the next publish redoes
  the automatic part (it is rewritten whole, so a half-done update heals).
- a worker whose lease was taken over may still finish its Notion write after
  the new holder's. It then cannot record its result, so it marks the record
  failed: the next publish rewrites the automatic part and Notion and the
  record agree again. Keep the gateway timeout shorter than ``lease``.
- duplicates found by key are reported, never deleted (the gateway raises).
HR values are never sent: the gateway writes automatic content only.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from job_matching.application.cards.models import (
    CardPublishRequest,
    CardPublishResult,
    PublishRecord,
    SelectionChange,
    SelectionSyncRequest,
    SelectionSyncResult,
    card_key,
)
from job_matching.application.contracts import (
    CardGateway,
    CardRenderer,
    PublishRecordStore,
)
from job_matching.domain.state import Card
from job_matching.shared.errors import JobMatchingError

IN_PROGRESS = ("creating", "updating")


class CardBusy(JobMatchingError):
    """Another worker holds this card right now; retry the step later."""


def content_hash(card: Card, markdown: str, renderer: str) -> str:
    """Hash of the automatic evaluation content.

    Changes when anything the card shows changes, including the salary
    reference and its status (both live on card.result). Selection state is
    excluded: selection_version and the 현재 선별 flag are compared separately.
    """
    payload = {
        "renderer": renderer,
        "markdown": markdown,
        "card": card.model_dump(mode="json", exclude={"selection_version"}),
    }
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    return "sha256:" + hashlib.sha256(data).hexdigest()


def prepare_request(
    card: Card,
    renderer: CardRenderer,
    *,
    results_version: str,
    revision: int,
    selected: bool = True,
) -> CardPublishRequest:
    markdown = renderer.render(card)
    return CardPublishRequest(
        card=card,
        markdown=markdown,
        results_version=results_version,
        content_hash=content_hash(card, markdown, renderer.version),
        selected=selected,
        revision=revision,
    )


class CardPublishingService:
    """Implements CardPublisher on a CardGateway and a PublishRecordStore."""

    def __init__(
        self,
        gateway: CardGateway,
        records: PublishRecordStore,
        *,
        lease: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._gateway = gateway
        self._records = records
        self._lease = lease
        self._clock = clock

    def _held(self, record: PublishRecord) -> bool:
        return (
            record.status in IN_PROGRESS
            and self._clock() - record.updated_at < self._lease
        )

    async def _claim(
        self, current: PublishRecord | None, new: PublishRecord
    ) -> PublishRecord:
        if not await self._records.replace(current, new):
            raise CardBusy(f"{new.card_key} changed while publishing")
        return new

    async def _finish(
        self, working: PublishRecord, done: PublishRecord
    ) -> PublishRecord:
        """Record a finished Notion write, or flag the card if the lease was lost.

        Losing the compare-and-set here means another worker took the record
        over while this one was writing, so the page may now hold this worker's
        content under the other's record. Marking it failed makes the next
        publish (or reconcile) rewrite the page instead of trusting the record.
        """
        if await self._records.replace(working, done):
            return done
        current = await self._records.get(working.card_key)
        if current is not None and current.status != "failed":
            await self._records.replace(
                current,
                current.model_copy(
                    update={"status": "failed", "updated_at": self._clock()}
                ),
            )
        raise CardBusy(f"{working.card_key} was taken over while publishing")

    async def publish(self, request: CardPublishRequest) -> CardPublishResult:
        key, card = request.card_key, request.card
        current = await self._records.get(key)
        if current is not None and current.revision > request.revision:
            return self._result(current, "stale")
        if current is not None and self._held(current):
            raise CardBusy(f"{key} is being published")

        if (
            current is not None
            and current.status == "published"
            and current.content_hash == request.content_hash
            and current.selection_version == card.selection_version
            and current.selected == request.selected
        ):
            if request.revision > current.revision:  # block older requests from now on
                await self._records.replace(
                    current,
                    current.model_copy(update={"revision": request.revision}),
                )
            return self._result(current, "unchanged")

        now = self._clock()
        working = await self._claim(
            current,
            PublishRecord(
                card_key=key,
                batch_id=card.batch_id,
                application_id=card.application.id,
                status="updating" if current and current.page_id else "creating",
                revision=request.revision,
                updated_at=now,
                page_id=current.page_id if current else None,
                page_url=current.page_url if current else None,
                content_hash=current.content_hash if current else None,
                selection_version=current.selection_version if current else None,
                selected=current.selected if current else False,
            ),
        )
        try:
            if working.page_id:
                page, action = (
                    await self._gateway.update(working.page_id, request),
                    "updated",
                )
            elif found := await self._gateway.find(key):  # recover a lost create
                page, action = (
                    await self._gateway.update(found.page_id, request),
                    "updated",
                )
            else:
                page, action = await self._gateway.create(request), "created"
        except BaseException:
            await self._records.replace(
                working,
                working.model_copy(
                    update={"status": "failed", "updated_at": self._clock()}
                ),
            )
            raise
        done = await self._finish(
            working,
            working.model_copy(
                update={
                    "status": "published",
                    "updated_at": self._clock(),
                    "page_id": page.page_id,
                    "page_url": page.url,
                    "content_hash": request.content_hash,
                    "selection_version": card.selection_version,
                    "selected": request.selected,
                }
            ),
        )
        return self._result(done, action)

    async def reconcile_selection(
        self, request: SelectionSyncRequest
    ) -> SelectionSyncResult:
        """Flip 현재 선별 on this batch's cards to match the selection.

        Deselected cards stay (HR history); re-included ones reuse their page.
        Cards never published (no page) are left to publish().
        """
        selected = set(request.selected)
        changed: list[SelectionChange] = []
        stale: list[str] = []
        for record in await self._records.list_batch(request.batch_id):
            if record.page_id is None:
                continue
            if record.revision > request.revision:
                stale.append(record.card_key)
                continue
            want = record.application_id in selected
            if (
                record.status == "published"
                and record.selected == want
                and record.selection_version == request.selection_version
            ):
                continue
            if self._held(record):
                raise CardBusy(f"{record.card_key} is being published")
            working = await self._claim(
                record,
                record.model_copy(
                    update={
                        "status": "updating",
                        "revision": request.revision,
                        "updated_at": self._clock(),
                    }
                ),
            )
            try:
                await self._gateway.set_selection(
                    record.page_id,
                    selected=want,
                    selection_version=request.selection_version,
                )
            except BaseException:
                await self._records.replace(
                    working,
                    working.model_copy(
                        update={"status": "failed", "updated_at": self._clock()}
                    ),
                )
                raise
            # A failed earlier publish keeps "failed" so publish() redoes the body.
            status = "published" if record.status == "published" else "failed"
            await self._finish(
                working,
                working.model_copy(
                    update={
                        "status": status,
                        "selected": want,
                        "selection_version": request.selection_version,
                        "updated_at": self._clock(),
                    }
                ),
            )
            changed.append(
                SelectionChange(
                    card_key=record.card_key,
                    application_id=record.application_id,
                    selected=want,
                )
            )
        return SelectionSyncResult(changed=changed, stale=stale)

    @staticmethod
    def _result(record: PublishRecord, action) -> CardPublishResult:
        return CardPublishResult(
            card_key=record.card_key,
            page_id=record.page_id or "",
            page_url=record.page_url or "",
            action=action,
            content_hash=record.content_hash or "",
            selection_version=record.selection_version or "",
        )


__all__ = [
    "CardBusy",
    "CardPublishingService",
    "card_key",
    "content_hash",
    "prepare_request",
]
