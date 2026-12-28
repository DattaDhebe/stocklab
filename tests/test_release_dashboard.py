"""A static summary of the forecast windows on either side of a cutoff."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def group(mature=0, pending=0, outside=0, first=0):
    return {
        "all": {"reservations": mature + pending + outside, "mature": mature,
                "pending": pending, "outside_calendar": outside, "digest": "HIDDEN_OFFER"},
        "first_per_issuer": {"reservations": first, "mature": first, "pending": 0, "outside_calendar": 0},
    }


def review():
    report = _report()
    report["release_review"] = {
        "before": "2025-01-01", "through": "2024-12-31", "study_id": "HIDDEN_STUDY",
        "swing": {"released": group(6, first=4), "withheld": group(2, first=1), "later": group(1, 1)},
        "positional": {"released": group(1), "withheld": group(3, 2, 2, first=2), "later": group(0, 1, 1)},
    }
    return report


class ReleaseDashboardTests(unittest.TestCase):
    def render(self, report):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "orders.html"
            before = deepcopy(report)
            write_order_dashboard(report, path)
            self.assertEqual(report, before)
            return path.read_text(encoding="utf-8")

    def test_static_split_uses_aggregate_offer_counts_and_no_identifiers(self):
        data = review()
        page = self.render(data)
        data["release_review"] = None
        ordinary = self.render(data)
        self.assertNotIn("release-chart", ordinary)
        self.assertNotIn("HIDDEN_", page)
        self.assertEqual(page.split("<script>")[1], ordinary.split("<script>")[1])
        self.assertEqual(page.count("<article"), ordinary.count("<article"))
        self.assertIn('<section class="release-chart">', page)
        chart = page.split('<section class="release-chart">')[1].split("</section>")[0]
        text = " ".join(" ".join(_Page(chart).text).split())
        for phrase in ("Forecast windows", "before 2025-01-01", "2024-12-31", "forecast offers",
                       "original funded accounts", "15 sessions", "90 sessions", "Released 6",
                       "Withheld 2", "Later 2", "Withheld 7", "3 mature", "2 pending",
                       "2 outside calendar", "4 first per issuer"):
            self.assertIn(phrase, text)
        self.assertEqual(chart.count('class="release-bar" aria-hidden="true"'), 2)
        self.assertIn('style="width:60.00000%"', chart)
        self.assertIn('style="width:70.00000%"', chart)

    def test_no_reservations_leaves_the_horizon_visible_without_a_bar(self):
        data = review()
        data["release_review"]["swing"] = {k: group() for k in ("released", "withheld", "later")}
        page = self.render(data)
        self.assertIn("No forecast offers", page)
        self.assertEqual(page.count('class="release-bar" aria-hidden="true"'), 1)

    def test_invalid_dates_totals_or_issuer_subsets_do_not_create_a_file(self):
        for change in (
            lambda r: r.update(before="<b>2025-01-01</b>"),
            lambda r: r.update(through="20250101"),
            lambda r: r.update(through=r["before"]),
            lambda r: r["swing"]["later"]["all"].update(pending=True),
            lambda r: r["swing"]["withheld"]["all"].update(reservations=1),
            lambda r: r["positional"]["released"]["all"].update(mature=-1),
            lambda r: r["positional"]["withheld"]["first_per_issuer"].update(mature=4, reservations=4),
            lambda r: r["positional"]["withheld"]["first_per_issuer"].update(pending=1),
        ):
            data = review()
            change(data["release_review"])
            with self.subTest(change=change), TemporaryDirectory() as folder:
                path = Path(folder) / "orders.html"
                with self.assertRaises(ValueError):
                    write_order_dashboard(data, path)
                self.assertFalse(path.exists())
