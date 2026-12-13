"""Local folder CardGateway: survives a new process, keeps HR fields untouched."""

import asyncio
import json
from types import SimpleNamespace

from job_matching.infrastructure.cards.local_files import INDEX, LocalFileCardGateway


def request(batch="b1", app="A", body="# 카드", digest="h1"):
    card = SimpleNamespace(batch_id=batch, application=SimpleNamespace(id=app))
    return SimpleNamespace(card=card, markdown=body, content_hash=digest)


def test_create_update_select_and_reopen(tmp_path):
    async def scenario():
        gateway = LocalFileCardGateway(tmp_path / "cards")
        page = await gateway.create(request())
        assert page.content_hash == "h1" and page.selected
        assert page.url.startswith("file:")
        await gateway.update(page.page_id, request(body="# 새 본문", digest="h2"))
        await gateway.set_selection(page.page_id, selected=False)
        reopened = LocalFileCardGateway(tmp_path / "cards")
        found = await reopened.find("b1", "A")
        listed = await reopened.list_batch("b1")
        missing = await reopened.find("b1", "Z")
        return page, found, listed, missing

    page, found, listed, missing = asyncio.run(scenario())
    assert (found.content_hash, found.selected) == ("h2", False)
    assert [c.application_id for c in listed] == ["A"] and missing is None
    folder = tmp_path / "cards"
    assert (folder / f"{page.page_id}.md").read_text(encoding="utf-8") == "# 새 본문"
    index = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    assert index[page.page_id]["hr_decision"] == "미검토"


def test_page_ids_are_safe_file_names(tmp_path):
    gateway = LocalFileCardGateway(tmp_path)
    page = asyncio.run(gateway.create(request(batch="b/1", app="..\\A")))
    assert "/" not in page.page_id and "\\" not in page.page_id
    assert (tmp_path / f"{page.page_id}.md").is_file()
