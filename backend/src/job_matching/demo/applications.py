"""Synthetic applicants for the local demo batch. All names and text are invented.

The set is chosen so one run shows every path the screens need: selected and
not selected applicants, an Unknown filled by the portfolio, an Unknown left
open (score range), a fact conflict
resolved by review, a conflict left for a person ("검토 필요"), salary success / not applicable / failed, a track without
weights (policy issue) and a résumé too short to read (parsing issue).

D01-D08 are mostly 경력; D09 adds a 경력 conflict the owner does not settle
(criterion "검토 필요"). N01-N03 add 신입 counterparts of the three main
outcomes: a normal evaluation (N01), an Unknown left open (N02) and an
unresolved conflict that needs review (N03). Which tracks have weights depends on the evaluation policy in
use: under a policy without 신입 weights the 신입 applicants (D06, N01-N03) end
with a policy issue instead of a score.
"""

from job_matching.demo.collaborators import DEMO_PHONE, SALARY_FAILS_AT_YEARS
from job_matching.domain.state import Application

FILLER = "합성 지원서 문장입니다. 실제 지원자와 무관한 데모용 텍스트를 채웁니다."


# Enough filler that the synthetic résumés pass a realistic minimum text length.
FILLER_LINES = 10


def _doc(*lines: str) -> bytes:
    body = [*lines, f"연락처 {DEMO_PHONE}", *[FILLER] * FILLER_LINES]
    return "\n".join(body).encode()


def _app(app_id: str, name: str, track="경력", portfolio=False) -> Application:
    return Application(
        id=app_id,
        name=name,
        track=track,
        resume_ref=f"demo/{app_id}/resume",
        portfolio_ref=f"demo/{app_id}/portfolio" if portfolio else None,
    )


def demo_batch() -> tuple[list[Application], dict[str, bytes]]:
    """Applications and their synthetic documents (ref -> bytes)."""
    years = int(SALARY_FAILS_AT_YEARS)
    people = [
        (
            _app("D01", "데모 지원자 가"),
            _doc(
                "C1 4 a",
                "C2 4 b",
                "C3 3 c",
                "C4 3 d",
                "C5 3 e",
                "연차 6",
                "희망 기본급 6500",
            ),
            None,
        ),
        (
            _app("D02", "데모 지원자 나", portfolio=True),
            _doc("C1 3 a", "C2 3 b", "C3 3 c", "C5 3 e", "연차 4", "희망 기본급 7500"),
            _doc("C4 3 portfolio design review"),
        ),
        (
            _app("D03", "데모 지원자 다"),
            _doc(
                "C1 3 a",
                "C2 3 b",
                "이의 C2 사실 2 b",
                "C3 3 c",
                "C4 2 d",
                "C5 4 e",
                "연차 2",
                "희망 기본급 4500",
            ),
            None,
        ),
        (
            _app("D04", "데모 지원자 라"),
            _doc(
                "C1 2 a",
                "C2 2 b",
                "C3 2 c",
                "C4 2 d",
                "C5 2 e",
                "연차 8",
                "희망 총보상 9000",
            ),
            None,
        ),
        (
            _app("D05", "데모 지원자 마"),
            _doc(
                "C1 3 a",
                "C2 2 b",
                "C3 3 c",
                "C4 2 d",
                "C5 3 e",
                f"연차 {years}",
                "희망 기본급 8000",
            ),
            None,
        ),
        (
            _app("D06", "데모 지원자 바", track="신입"),
            _doc(
                "C1 3 a",
                "C2 2 b",
                "C3 2 c",
                "C4 2 d",
                "C5 3 e",
                "연차 0",
                "희망 기본급 4000",
            ),
            None,
        ),
        (_app("D07", "데모 지원자 사"), b"C1 3", None),
        (
            _app("D08", "데모 지원자 아"),
            _doc("C1 4 a", "C2 3 b", "C3 4 c", "C5 3 e", "연차 5", "희망 기본급 6000"),
            None,
        ),
        (  # 신입: normal evaluation
            _app("N01", "데모 지원자 자", track="신입"),
            _doc(
                "C1 3 a",
                "C2 3 b",
                "C3 4 c",
                "C4 3 d",
                "C5 4 e",
                "연차 0",
                "희망 기본급 4200",
            ),
            None,
        ),
        (  # 신입: C4 left Unknown -> score range
            _app("N02", "데모 지원자 차", track="신입"),
            _doc("C1 3 a", "C2 2 b", "C3 3 c", "C5 3 e", "연차 1", "희망 기본급 4000"),
            None,
        ),
        (  # 경력: conflict on C3 the owner does not settle -> 검토 필요
            _app("D09", "데모 지원자 타"),
            _doc(
                "C1 3 a",
                "C2 3 b",
                "C3 4 c",
                "이의 C3 사실 2 고수 c",
                "C4 3 d",
                "C5 3 e",
                "연차 7",
                "희망 기본급 7000",
            ),
            None,
        ),
        (  # 신입: conflict on C3 the owner does not settle -> 검토 필요
            _app("N03", "데모 지원자 카", track="신입"),
            _doc(
                "C1 2 a",
                "C2 3 b",
                "C3 3 c",
                "이의 C3 사실 2 고수 c",
                "C4 2 d",
                "C5 3 e",
                "연차 0",
                "희망 기본급 3800",
            ),
            None,
        ),
    ]
    files: dict[str, bytes] = {}
    for app, resume, portfolio in people:
        files[app.resume_ref] = resume
        if portfolio is not None:
            files[app.portfolio_ref] = portfolio
    return [p[0] for p in people], files
