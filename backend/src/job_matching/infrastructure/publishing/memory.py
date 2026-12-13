"""In-memory publishing records: tests and the memory checkpointer mode only.

Lost on restart, like InMemorySaver; persistent runs use the PostgreSQL store.
"""

import asyncio

from job_matching.application.cards.models import PublishRecord


class InMemoryPublishRecordStore:
    def __init__(self, environment: str) -> None:
        self.environment = environment
        self._records: dict[str, PublishRecord] = {}
        self._lock = asyncio.Lock()

    async def get(self, card_key: str) -> PublishRecord | None:
        return self._records.get(card_key)

    async def replace(self, expected: PublishRecord | None, new: PublishRecord) -> bool:
        async with self._lock:
            if self._records.get(new.card_key) != expected:
                return False
            self._records[new.card_key] = new
            return True

    async def list_batch(self, batch_id: str) -> list[PublishRecord]:
        return sorted(
            (r for r in self._records.values() if r.batch_id == batch_id),
            key=lambda r: r.card_key,
        )
