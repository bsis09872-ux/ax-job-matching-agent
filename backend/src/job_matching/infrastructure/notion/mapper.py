"""CardPublishRequest → Notion properties and body (card design v3 §3, §5).

Only automatic properties are produced; the HR decision is initialised once,
at creation, and never sent again. Salary amounts are not in any property.
Every automatic property but 현재 선별 and 발행 갱신일 is also printed in the
body, so the body hash covers it.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from job_matching.application.cards.models import CardPublishRequest
from job_matching.infrastructure.notion.blocks import (
    block,
    markdown_to_blocks,
    rich_text,
)
from job_matching.infrastructure.notion.schema import (
    AUTOMATIC,
    CONTENT_HASH,
    HR_DECISION_DEFAULT,
    SELECTION,
)

# The automatic body region: from this heading to the first divider after it.
ANCHOR = "자동 생성 영역 — 다음 구분선까지 발행할 때마다 다시 씁니다"
HR_HEADING = "HR 메모"


def _text(value: str) -> dict[str, Any]:
    return {"rich_text": rich_text(value)}


def automatic_properties(
    request: CardPublishRequest, now: Callable[[], datetime]
) -> dict[str, Any]:
    card = request.card
    app, rank, score = card.application, card.rank, card.result.score
    props = {
        "이름": {"title": rich_text(app.name)},
        "트랙": {"select": {"name": app.track}},
        "순위 범위": {"select": {"name": rank.scope}},
        "순위": {"number": rank.rank},
        "대표 점수": {"number": score.value},
        "기준 확인율": {"number": score.coverage},
        "포트폴리오": {"checkbox": app.portfolio_submitted},
        "이력서 원본": _text(app.resume_ref),
        "현재 선별": {"checkbox": True},  # only selected cards are published
        "배치 ID": _text(card.batch_id),
        "지원서 ID": _text(app.id),
        CONTENT_HASH: _text(request.content_hash),
        "발행 갱신일": {"date": {"start": now().isoformat()}},
    }
    assert set(props) == AUTOMATIC
    return props


def initial_hr_properties() -> dict[str, Any]:
    return {"HR 결정": {"select": {"name": HR_DECISION_DEFAULT}}}


def without_hash(properties: dict[str, Any]) -> dict[str, Any]:
    """The same properties with an empty hash: written before the body, so a
    card whose body write fails never looks up to date."""
    return properties | {CONTENT_HASH: _text("")}


def selection_properties(selected: bool, now: Callable[[], datetime]) -> dict[str, Any]:
    props = {
        "현재 선별": {"checkbox": selected},
        "발행 갱신일": {"date": {"start": now().isoformat()}},
    }
    assert set(props) == SELECTION
    return props


def automatic_blocks(request: CardPublishRequest) -> list[dict[str, Any]]:
    return markdown_to_blocks(request.markdown)


def page_frame() -> list[dict[str, Any]]:
    """Blocks a new card starts with; automatic blocks go after the anchor."""
    return [
        block("heading_2", ANCHOR),
        block("divider"),
        block("heading_2", HR_HEADING),
        block("paragraph", ""),
    ]


def is_anchor(item: dict[str, Any]) -> bool:
    if item.get("type") != "heading_2":
        return False
    texts = item.get("heading_2", {}).get("rich_text", [])
    plain = "".join(
        t.get("plain_text") or t.get("text", {}).get("content", "") for t in texts
    )
    return plain == ANCHOR
