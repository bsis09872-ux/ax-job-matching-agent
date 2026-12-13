"""A fake Notion API for offline tests. All IDs and names are synthetic."""

import json

import httpx2

DEV_TOKEN = "ntn_fake_dev_token_for_tests_only"
DATABASE_ID = "11111111-2222-3333-4444-555555555555"
OTHER_DATABASE_ID = "99999999-8888-7777-6666-555555555555"
DATA_SOURCE_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SECRET_MESSAGE = "Could not find database with ID secret-detail"


def error(status, code):
    return httpx2.Response(
        status, json={"object": "error", "code": code, "message": SECRET_MESSAGE}
    )


class FakeNotion:
    """Routes GET requests; records every request so tests can assert on them."""

    def __init__(self, *, data_sources=1, token=DEV_TOKEN):
        self.token = token
        self.data_sources = data_sources
        self.requests: list[httpx2.Request] = []
        self.overrides: dict[str, list[httpx2.Response]] = {}

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        path = request.url.path
        if queued := self.overrides.get(path):
            return queued.pop(0)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return error(401, "unauthorized")
        if path == "/v1/users/me":
            return httpx2.Response(
                200, json={"object": "user", "type": "bot", "name": "fake-dev-bot"}
            )
        if path == f"/v1/databases/{DATABASE_ID}":
            sources = [
                {"id": DATA_SOURCE_ID, "name": "cards"}
                for _ in range(self.data_sources)
            ]
            return httpx2.Response(
                200, json={"object": "database", "data_sources": sources}
            )
        if path == f"/v1/data_sources/{DATA_SOURCE_ID}":
            return httpx2.Response(
                200,
                json={
                    "object": "data_source",
                    "properties": {
                        "이름": {"id": "title", "type": "title", "title": {}},
                        "메모": {"id": "x", "type": "rich_text", "rich_text": {}},
                    },
                },
            )
        return error(404, "object_not_found")


def body(request: httpx2.Request) -> dict:
    return json.loads(request.content) if request.content else {}
