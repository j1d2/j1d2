"""Tests for profile_cards.py. Run: python3 -m unittest discover -s .github/scripts"""

import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import profile_cards as cards

TODAY = date(2026, 3, 10)


def days(*counts: int) -> tuple[cards.Day, ...]:
    """Make consecutive days ending today."""
    start = TODAY - timedelta(days=len(counts) - 1)
    return tuple(cards.Day(start + timedelta(days=i), n) for i, n in enumerate(counts))


STATS = cards.Stats(
    commits=1234,
    pulls=56,
    issues=7,
    contributions=1305,
    days=days(*([3] * 400)),
    languages=(("Python", 90), ("C", 10)),
)


class Streaks(unittest.TestCase):
    def test_streaks(self) -> None:
        for counts, expected in (
            ((1, 1, 0, 1, 1, 1), (3, 3)),
            ((1, 1, 1, 0, 1, 0), (1, 3)),  # today isn't over, so a quiet today doesn't end it
            ((1, 1, 0, 0), (0, 2)),
            ((0,), (0, 0)),
        ):
            with self.subTest(counts=counts):
                self.assertEqual(cards.streaks(days(*counts)), expected)


class Months(unittest.TestCase):
    def test_the_last_twelve_months_are_added_up(self) -> None:
        old, this = cards.Day(date(2025, 3, 31), 9), cards.Day(date(2026, 3, 1), 2)
        got = cards.monthly((old, cards.Day(date(2025, 4, 1), 5), this, cards.Day(TODAY, 1)), TODAY)
        self.assertEqual(len(got), 12)
        self.assertEqual((got[0], got[-1]), (("Apr", 5), ("Mar", 3)))
        self.assertEqual(sum(n for _, n in got), 8)


class Languages(unittest.TestCase):
    def test_small_ones_are_grouped_and_notebooks_left_out(self) -> None:
        sizes = {"A": 50, "B": 30, "C": 15, "D": 5, "Jupyter Notebook": 900}
        self.assertEqual(
            cards.language_shares(sizes, keep=2), (("A", 50.0), ("B", 30.0), ("Other", 20.0))
        )

    def test_no_code_gives_nothing(self) -> None:
        self.assertEqual(cards.language_shares({}, keep=2), ())


class Parsing(unittest.TestCase):
    def test_years_are_added_up_and_future_days_dropped(self) -> None:
        year = {
            "contributionCalendar": {
                "totalContributions": 9,
                "weeks": [
                    {
                        "contributionDays": [
                            {"date": "2026-03-10", "contributionCount": 9},
                            {"date": "2026-03-11", "contributionCount": 0},
                        ]
                    }
                ],
            },
        }
        user = {"pullRequests": {"totalCount": 2}, "issues": {"totalCount": 1}, "y2026": year}
        stats = cards.parse_stats(user, 5, {"Go": 1}, TODAY)
        self.assertEqual((stats.commits, stats.pulls, stats.issues), (5, 2, 1))
        self.assertEqual(stats.days, (cards.Day(TODAY, 9),))


class Cards(unittest.TestCase):
    def test_every_card_is_valid_svg_with_a_label(self) -> None:
        drawn = cards.draw_all(STATS, TODAY)
        self.assertEqual(len(drawn), 5)
        for name, svg in drawn.items():
            with self.subTest(name=name):
                root = ET.fromstring(svg)
                self.assertTrue(root.get("aria-label"))
                self.assertNotIn("nan", svg.lower())

    def test_a_new_account_still_draws(self) -> None:
        empty = cards.Stats(0, 0, 0, 0, days(0), ())
        for svg in cards.draw_all(empty, TODAY).values():
            ET.fromstring(svg)


class Privacy(unittest.TestCase):
    def test_no_query_asks_for_a_repo_name_or_link(self) -> None:
        """The logs and images are public, so names must never be fetched at all."""
        for query in (cards.REPOS_QUERY, cards.stats_query((2026,))):
            for word in ("nameWithOwner", "url", "description", "commitContributionsByRepository"):
                self.assertNotIn(word, query)
        self.assertEqual(cards.REPOS_QUERY.count("name"), 1)  # the language's name


if __name__ == "__main__":
    unittest.main()
