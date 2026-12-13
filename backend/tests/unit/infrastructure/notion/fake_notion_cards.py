"""A fake Notion card database that also accepts writes. Synthetic IDs only."""

import json
import re
from itertools import count

import httpx2

TOKEN = "ntn_fake_card_token_for_tests_only"
DATABASE_ID = "11111111222233334444555555555555"
DATA_SOURCE_ID = "aaaaaaaabbbbccccddddeeeeeeeeeeee"


def error(status, code):
    return httpx2.Response(
        status, json={"object": "error", "code": code, "message": "x"}
    )


def text_of(item: dict) -> str:
    kind = item["type"]
    return "".join(
        t["text"]["content"] for t in item.get(kind, {}).get("rich_text", [])
    )


class FakeCardNotion:
    def __init__(self, properties: dict | None = None) -> None:
        self.properties = (
            properties
            if properties is not None
            else {"이름": {"type": "title", "title": {}}}
        )
        self.pages: dict[str, dict] = {}  # id -> {"properties", "children": [ids]}
        self.blocks: dict[str, dict] = {}
        self.requests: list[httpx2.Request] = []
        self.fail: dict[
            tuple[str, str], list[int]
        ] = {}  # (method, path regex) -> statuses
        self._ids = count(1)

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    def _id(self) -> str:
        return f"{next(self._ids):032x}"

    def _add_block(self, item: dict) -> str:
        block_id = self._id()
        self.blocks[block_id] = {**item, "id": block_id}
        return block_id

    def children(self, page_id: str) -> list[dict]:
        return [self.blocks[i] for i in self.pages[page_id]["children"]]

    def body_texts(self, page_id: str) -> list[tuple[str, str]]:
        return [
            (b["type"], text_of(b) if b["type"] != "table" else "")
            for b in self.children(page_id)
        ]

    def page_json(self, page_id: str) -> dict:
        """A page as Notion returns it: rich text items carry plain_text."""
        props = {}
        for name, value in self.pages[page_id]["properties"].items():
            if "rich_text" in value:
                items = [
                    {**t, "plain_text": t["text"]["content"]}
                    for t in value["rich_text"]
                ]
                props[name] = {"type": "rich_text", "rich_text": items}
            elif "checkbox" in value:
                props[name] = {"type": "checkbox", **value}
        return {
            "id": page_id,
            "url": f"https://notion.example/{page_id}",
            "properties": props,
        }

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        method, path = request.method, request.url.path
        for (m, pattern), statuses in self.fail.items():
            if m == method and re.fullmatch(pattern, path) and statuses:
                return error(statuses.pop(0), "service_unavailable")
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return error(401, "unauthorized")
        body = json.loads(request.content) if request.content else {}
        if path == f"/v1/databases/{DATABASE_ID}":
            return httpx2.Response(200, json={"data_sources": [{"id": DATA_SOURCE_ID}]})
        if path == f"/v1/data_sources/{DATA_SOURCE_ID}":
            if method == "PATCH":
                for name, definition in body["properties"].items():
                    (kind,) = definition
                    self.properties[name] = {"type": kind, **definition}
            return httpx2.Response(200, json={"properties": self.properties})
        if path == f"/v1/data_sources/{DATA_SOURCE_ID}/query":
            wanted = {
                f["property"]: f["rich_text"]["equals"] for f in body["filter"]["and"]
            }
            found = [
                self.page_json(pid)
                for pid, p in self.pages.items()
                if all(
                    text_of({"type": "x", "x": p["properties"].get(name, {})}) == value
                    for name, value in wanted.items()
                )
            ]
            return httpx2.Response(
                200, json={"results": found[: body.get("page_size", 100)]}
            )
        if path == "/v1/pages" and method == "POST":
            page_id = self._id()
            self.pages[page_id] = {
                "properties": dict(body["properties"]),
                "children": [self._add_block(c) for c in body.get("children", [])],
            }
            return httpx2.Response(200, json=self.page_json(page_id))
        if m := re.fullmatch(r"/v1/pages/(\w+)", path):
            page = self.pages[m.group(1)]
            page["properties"] |= body["properties"]
            return httpx2.Response(200, json=self.page_json(m.group(1)))
        if m := re.fullmatch(r"/v1/blocks/(\w+)/children", path):
            page = self.pages[m.group(1)]
            if method == "GET":
                return httpx2.Response(
                    200, json={"results": self.children(m.group(1)), "has_more": False}
                )
            new = [self._add_block(c) for c in body["children"]]
            at = (
                page["children"].index(body["after"]) + 1
                if "after" in body
                else len(page["children"])
            )
            page["children"][at:at] = new
            return httpx2.Response(200, json={"results": [self.blocks[i] for i in new]})
        if m := re.fullmatch(r"/v1/blocks/(\w+)", path):
            for page in self.pages.values():
                if m.group(1) in page["children"]:
                    page["children"].remove(m.group(1))
            return httpx2.Response(200, json={"id": m.group(1)})
        return error(404, "object_not_found")
