"""Offline smoke tests for the preview routes."""

import unittest

from .preview import NAV, STATES, page


class PreviewTest(unittest.TestCase):
    def test_states(self):
        for path in [*NAV, "/people/1", "/people/37", "/people/48"]:
            for state in STATES:
                with self.subTest(path=path, state=state):
                    html = page(f"{path}?state={state}")
                    self.assertIn('<html lang="ko">', html)
                    self.assertEqual(html.count("<h1>"), 1)

    def test_unknown_route(self):
        for path in ["/people/0", "/people/49", "/../sample.py"]:
            self.assertIsNone(page(path))

    def test_tracks(self):
        for track, size, completed in (("신입", 20, 15), ("경력", 28, 21)):
            roster = page(f"/people?track={track}")
            self.assertEqual(roster.count("<tr data-id="), size)
            self.assertEqual(roster.count('data-status="완료"'), completed)
            self.assertIn(f"<strong>{size}</strong>", page(f"/?track={track}"))
            self.assertEqual(
                page(f"/people?track={track}&state=done").count('data-status="완료"'),
                size,
            )

    def test_track_ranks(self):
        from .sample import sample_track

        ranks = {"신입": 0, "경력": 0}
        roster = page("/people?state=done")
        for i in range(1, 49):
            track = sample_track(i)
            ranks[track] += 1
            label = f"{track} {ranks[track]}위"
            self.assertIn(f'<tr data-id="{i}" data-rank="{label}"', roster)
            detail = page(f"/people/{i}?state=done")
            self.assertIn(f"{track} 순위", detail)
            self.assertIn(f"순위: {label}", detail)
        self.assertEqual(ranks, {"신입": 20, "경력": 28})

    def test_batch_scopes(self):
        for track, count in [("", 48), ("신입", 20), ("경력", 28)]:
            self.assertIn(
                f'value="{track}" data-size="{count}" checked',
                page(f"/batch?track={track}"),
            )
            self.assertIn(
                f"/ {count}명 평가 완료", page(f"/progress?state=done&track={track}")
            )

    def test_progress(self):
        self.assertIn("75%", page("/"))
        self.assertIn("100%", page("/?state=done"))

    def test_selection_inputs_and_order(self):
        batch = page("/batch")
        for group, size in [("신입", 20), ("경력", 28)]:
            self.assertIn(f'name="{group}" min="0" max="{size}"', batch)
        roster = page("/people?state=done")
        self.assertIn('id="only"', roster)
        self.assertIn('<td class="score">61.9</td>', roster)
        labels = [
            f'data-rank="{group} {rank}위"'
            for group, size in [("신입", 20), ("경력", 28)]
            for rank in range(1, size + 1)
        ]
        positions = [roster.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))

    def test_batch_flow(self):
        self.assertIn('action="/progress"', page("/batch"))
        self.assertIn('name="run" value="start"', page("/batch"))
        self.assertIn('href="/people?state=done"', page("/progress?state=done"))
        self.assertIn(
            'href="/systems?state=error&from=progress"', page("/progress?state=error")
        )
        self.assertIn('id="check"', page("/systems?state=error"))
