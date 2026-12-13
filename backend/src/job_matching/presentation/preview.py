"""Run with python -m job_matching.presentation.preview."""

import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .sample import preview_selection, project, read_report

ROOT = Path(__file__).parent
ENV = Environment(
    loader=FileSystemLoader(ROOT / "templates"),
    autoescape=True,
    undefined=StrictUndefined,
)
NAV = {
    "/": (
        "dashboard",
        "대시보드",
        "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    ),
    "/batch": ("batch", "배치 실행", "M5 4v16l15-8z"),
    "/progress": ("progress", "평가 진행 현황", "M3 12h4l3-8 4 16 3-8h4"),
    "/people": (
        "people",
        "지원자 목록",
        "M4 21v-2a6 6 0 0 1 12 0v2 M10 3a4 4 0 1 0 .01 8A4 4 0 0 0 10 3 M17 4q6 3 0 6 M18 14q4 1 3 7",
    ),
    "/systems": (
        "systems",
        "시스템 연동 상태",
        "M9 15l6-6 M10 8l3-3a4 4 0 0 1 6 6l-3 3 M14 16l-3 3a4 4 0 0 1-6-6l3-3",
    ),
}
STATES = dict(
    normal="보고서",
    done="완료",
    empty="데이터 없음",
    loading="불러오는 중",
    error="오류",
)
SYSTEMS = [
    ("Google Drive", "지원서 불러오기"),
    ("평가 엔진", "지원서 분석 및 근거 확인"),
    ("Notion", "평가 카드 발행"),
]


def page(url, report=None):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    state = query.get("state", ["normal"])[0]
    if state not in STATES:
        state = "normal"
    path = parts.path
    active = "/people" if path.startswith("/people/") else path
    if active not in NAV:
        return None
    view, title, _ = NAV[active]
    try:
        data = project(read_report() if report is None else report)
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
        return "<html lang='ko'><meta charset='utf-8'><h1>합성 보고서를 열 수 없습니다</h1><p>BATCH_REPORT_PATH와 BatchReport v1 형식을 확인하세요.</p></html>"
    track = query.get("track", [""])[0]
    if track not in data["tracks"]:
        track = ""
    changes = {}
    if path == "/progress" and query.get("run") == ["start"]:
        try:
            changes = preview_selection(data, query, track)
        except ValueError:
            return '<html lang="ko"><meta charset="utf-8"><p>선별 인원을 확인하세요.</p><a href="/batch">배치 실행</a></html>'
    person = None
    if active != path:
        person = next(
            (
                p
                for p in data["rows"]
                if p["application_id"] == unquote(path[len("/people/") :])
            ),
            None,
        )
        if not person:
            return None
        view, title = "detail", "지원자 상세"
    people = [p for p in data["rows"] if not track or p["track"] == track]
    if state == "empty":
        people = []
    flags = list(dict.fromkeys(f for p in people for f in p["flags"]))
    return ENV.get_template(view + ".html").render(
        **data,
        changes=changes,
        people=people,
        flags=flags,
        track=track,
        nav=NAV,
        active=active,
        title=title,
        path=path,
        state=state,
        states=STATES,
        systems=SYSTEMS,
        person=person,
    )


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        css = self.path == "/style.css"
        body = (
            (ROOT / "style.css").read_text(encoding="utf-8") if css else page(self.path)
        )
        if body is None:
            self.send_error(404)
            return
        data = body.encode()
        self.send_response(200)
        self.send_header(
            "Content-Type", ("text/css" if css else "text/html") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
        print("http://127.0.0.1:8765", flush=True)
        server.serve_forever()
