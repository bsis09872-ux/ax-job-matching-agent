"""Run with python -m job_matching.presentation.preview."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from job_matching.application.card import CRITERIA, _summary, render_card

from .sample import make_card, sample_rank, sample_score, sample_track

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
    normal="진행 중",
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


def page(url):
    parts = urlsplit(url)
    state = parse_qs(parts.query).get("state", ["normal"])[0]
    if state not in STATES:
        state = "normal"
    path = parts.path
    active = "/people" if path.startswith("/people/") else path
    if active not in NAV:
        return None
    view, title, _ = NAV[active]
    people = []
    for i in range(1, 49):
        name = (
            "김이박최정윤강한"[(i - 1) % 8]
            + "서연 지훈 유진 도현 민서 수현 하준 예린 시우 은우 다은 현우".split()[
                ((i - 1) % 12 + (i - 1) // 12) % 12
            ]
        )
        rank = sample_rank(i) if i <= 36 or state == "done" else None
        people.append(
            dict(
                id=i,
                track=sample_track(i),
                position=sample_rank(i),
                score=sample_score(i),
                name=name,
                rank=rank,
                status="완료" if rank else "평가 중" if i <= 44 else "대기",
            )
        )
    person = card = None
    if active != path:
        person = next((p for p in people if path == f"/people/{p['id']}"), None)
        if person is None:
            return None
        view, title = "detail", "지원자 상세"
        ready = parse_qs(parts.query).get("ready", [""])[0]
        if state == "normal" and ready in {"1", "0"}:
            person["rank"] = person["position"] if ready == "1" else None
            person["status"] = "완료" if ready == "1" else "대기"
        if person["rank"] and state in ("normal", "done"):
            card = make_card(person["id"], person["name"])
    track = parse_qs(parts.query).get("track", [""])[0]
    if track not in ("신입", "경력"):
        track = ""
    tracks = {key: sum(p["track"] == key for p in people) for key in ("신입", "경력")}
    roster = {p["id"]: p["track"] for p in people}
    if track and path in ("/", "/people", "/progress"):
        people = [p for p in people if p["track"] == track]
    if path == "/people":
        people.sort(key=lambda p: (p["track"] != "신입", p["position"]))
    hourly = []
    end = 0
    for size in [4, 6, 5, 9, 7, 8, 9] if state == "done" else [3, 5, 4, 7, 5, 8, 4]:
        hourly.append(sum(end < p["id"] <= end + size for p in people))
        end += size
    return ENV.get_template(view + ".html").render(
        track=track,
        tracks=tracks,
        roster=roster,
        hourly=hourly,
        nav=NAV,
        active=active,
        title=title,
        path=path,
        state=state,
        states=STATES,
        systems=SYSTEMS,
        people=[] if state == "empty" else people,
        person=person,
        labels=CRITERIA,
        highlights=_summary(card) if card else [],
        card=card,
        rendered=render_card(card) if card else "",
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
