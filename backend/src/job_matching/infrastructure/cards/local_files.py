"""CardGateway over a local folder: one Markdown file per card plus an index.

For evaluation runs before Notion writes are approved. The publishing rules
(CardPublishingService) run unchanged on top; only the database is a folder.
Cards hold applicant names and evidence quotes, so the folder must stay out
of every repository (choose a path outside the working tree or under an
ignored folder).
"""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from job_matching.application.cards.models import CardPage, CardPublishRequest

INDEX = "cards.json"
_SAFE = re.compile(r"[^0-9A-Za-z_.-]")


@dataclass
class LocalFileCardGateway:
    directory: Path

    def __post_init__(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)

    # ── index ────────────────────────────────────────────
    def _load(self) -> dict[str, dict]:
        path = self.directory / INDEX
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, pages: dict[str, dict]) -> None:
        tmp = self.directory / f".{INDEX}.tmp"
        tmp.write_text(
            json.dumps(pages, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, self.directory / INDEX)

    def _card(self, page: dict) -> CardPage:
        return CardPage(
            page_id=page["id"],
            url=(self.directory / page["file"]).resolve().as_uri(),
            application_id=page["app"],
            content_hash=page["hash"],
            selected=page["selected"],
        )

    # ── CardGateway ──────────────────────────────────────
    async def find(self, batch_id: str, application_id: str) -> CardPage | None:
        found = [
            p
            for p in self._load().values()
            if p["batch"] == batch_id and p["app"] == application_id
        ]
        if len(found) > 1:
            raise RuntimeError("duplicate_cards")
        return self._card(found[0]) if found else None

    async def list_batch(self, batch_id: str) -> list[CardPage]:
        return [self._card(p) for p in self._load().values() if p["batch"] == batch_id]

    async def create(self, request: CardPublishRequest) -> CardPage:
        pages = self._load()
        batch, app = request.card.batch_id, request.card.application.id
        page_id = _SAFE.sub("_", f"{batch}--{app}")
        pages[page_id] = {
            "id": page_id,
            "file": f"{page_id}.md",
            "batch": batch,
            "app": app,
            "hash": "",
            "selected": True,
            "hr_decision": "미검토",
        }
        self._save(pages)
        return await self.update(page_id, request)

    async def update(self, page_id: str, request: CardPublishRequest) -> CardPage:
        pages = self._load()
        page = pages[page_id]
        (self.directory / page["file"]).write_text(request.markdown, encoding="utf-8")
        page |= {
            "hash": request.content_hash,
            "selected": True,
        }  # body first, hash last
        self._save(pages)
        return self._card(page)

    async def set_selection(self, page_id: str, *, selected: bool) -> None:
        pages = self._load()
        pages[page_id]["selected"] = selected
        self._save(pages)
