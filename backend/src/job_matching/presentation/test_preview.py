"""Synthetic projections only. No private policies or external services."""

import unittest

from .preview import NAV, STATES, page
from .sample import preview_selection, project


def example():
    applicants = []
    for i, (track, position) in enumerate(
        [("신입", None), ("경력", 1), ("경력", 1)], 1
    ):
        key = f"demo-{i}"
        rank = (
            dict(
                application_id=key,
                scope=track,
                rank=position,
                value=73,
                low=60,
                high=80,
            )
            if position
            else None
        )
        applicants.append(
            dict(
                application_id=key,
                name=f"예시 {i}",
                track=track,
                portfolio_submitted=False,
                rank=rank,
                score=dict(
                    value=73,
                    low=60,
                    high=80,
                    coverage=80,
                    unknown=["C1"] if i == 2 else [],
                    unresolved=["C2"] if i == 3 else [],
                )
                if rank
                else None,
                status="selected" if rank else "excluded",
                issues=[]
                if rank
                else [dict(stage="정책", detail="합성 입력 누락", retries=0)],
                card_markdown="# 평가 카드\n## 결과\n<script>test</script>"
                if rank
                else None,
            )
        )
    return dict(
        report_version="1",
        synthetic=True,
        batch_id="demo",
        posting_id="test",
        posting_version="v",
        policy_versions={},
        selection_policy_version="demo",
        results_version=None,
        counts=dict(applications=3, evaluated=3, rankable=2, selected=2, excluded=1),
        selections=[
            dict(scope="신입", n=0, target=0, selected=0, tie_added=0, excluded=1),
            dict(scope="경력", n=2, target=1, selected=2, tie_added=1, excluded=0),
        ],
        applicants=applicants,
        batch_issues=[],
    )


class PreviewTest(unittest.TestCase):
    def test_pages(self):
        for path in [*NAV, "/people/demo-1", "/people/demo-2"]:
            for state in STATES:
                self.assertIn("<h1>", page(f"{path}?state={state}", example()))
        self.assertIsNone(page("/people/missing", example()))

    def test_flags(self):
        r = example()
        for label in ["시스템 제외", "Unknown", "검토 필요"]:
            self.assertIn(label, page("/people", r))
        self.assertNotIn("Unknown", page("/people?track=신입", r))
        self.assertIn("합성 입력 누락", page("/people/demo-1", r))
        self.assertNotIn("<script>test", page("/people/demo-2", r))

    def test_refreshed_results(self):
        r = example()
        before = project(r)
        p = r["applicants"][0]
        p.update(
            rank=dict(
                application_id=p["application_id"],
                scope=p["track"],
                rank=1,
                value=91,
                low=91,
                high=91,
            ),
            score=dict(
                value=91, low=91, high=91, coverage=100, unknown=[], unresolved=[]
            ),
            status="selected",
            issues=[],
        )
        r["selections"][0].update(n=1, target=1, selected=1, excluded=0)
        r["counts"].update(rankable=3, selected=3, excluded=0)
        self.assertNotEqual(before["signature"], project(r)["signature"])
        html = page("/people?track=신입", r)
        self.assertIn("신입 1위", html)
        self.assertIn(">91<", html)
        self.assertNotIn("시스템 제외", html)

    def test_boundary(self):
        r = example()
        r["selections"][1]["target"] = 2
        self.assertEqual(
            len(preview_selection(project(r), {"경력": ["1"]}, "경력")["경력"]["ids"]),
            2,
        )
        self.assertEqual(preview_selection(project(r), {}, ""), {})

    def test_invalid_input(self):
        for field, value in [("synthetic", False), ("report_version", "unsupported")]:
            with self.assertRaises(ValueError):
                project({**example(), field: value})
