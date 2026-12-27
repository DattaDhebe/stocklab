"""Offline breadth charts on a fictional date sequence and paired outcomes."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_recency_dashboard import _data


def report(*, recent=False):
    data = _data()
    data["breadth_review"] = deepcopy(data["recency_review"])
    if not recent:
        del data["recency_review"]
    case, = data["funded"]["scenarios"]
    for source in (case, case["order_review"]):
        source["breadth"] = source.pop("recent")
    for name in ("swing", "positional"):
        study = data[name]["breadth_gap"] = deepcopy(data[name]["recency"])
        del study["training"]["effective_dates"]
        models = study["comparison"]["overall"]["normal"]["all"]["models"]
        models["breadth"] = models.pop("recent")
    details = []
    for i, fast in enumerate((1, 2, 3, 4, 5, 6, 7, 10)):
        day = date(2025, 1, 6) + timedelta(weeks=i)
        gap = 10 * (fast - 4)
        details.append({"signal_date": str(day), "as_of": str(day - timedelta(days=3)),
                        "measured": 10, "population": 15, "above_sma50": fast, "above_sma200": 4,
                        "gap_pp": float(gap), "feature": min(4., gap / 10), "source": "<img src=HIDDEN>"})
    data["breadth_history"] = {"signal_dates": 11, "omitted": 3, "details": details}
    return data


class BreadthDashboardTests(unittest.TestCase):
    def render(self, data):
        original = deepcopy(data)
        with TemporaryDirectory() as root:
            path = Path(root) / "orders.html"
            write_order_dashboard(data, path)
            self.assertEqual(data, original)
            return path.read_text(encoding="utf-8")

    def test_signed_raw_chart_is_bounded_and_separate_from_account_selection(self):
        data = report()
        html = self.render(data)
        del data["breadth_review"]
        base = self.render(data)
        self.assertEqual(html.split("<script>")[1], base.split("<script>")[1])
        self.assertEqual(html.count("<article"), base.count("<article"))
        self.assertGreater(html.index("Prior-session breadth gap"), html.rindex("</article>"))
        self.assertNotIn("Prior-session breadth gap", base)
        self.assertIn("<option>Breadth</option>", html)
        self.assertNotIn("HIDDEN", html)
        self.assertNotIn("effective dates", html)
        self.assertNotIn("2025-01-13", html)
        self.assertLess(html.index("2025-02-24"), html.index("2025-01-20"))
        self.assertEqual(html.count('class="gap-bar"'), 6)
        self.assertIn('class="gap-right" style="width:50.00000%"', html)
        self.assertIn('class="gap-left"', html)
        text = " ".join(" ".join(_Page(html).text).split())
        for fragment in ("12 historical swing checks", "7 passed", "1 failed", "4 unknown", "2025-02-21",
                         "Latest 6 of 11", "10 of 15", "+60.00 pp", "-10.00 pp", "0.00 pp", "50-session",
                         "200-session", "90 paired sales", "45 adjusted", "Spaced", "Brier", "381 sales",
                         "160 dates", "First adjustment", "2024-03-15", "No paired sales", "300 sales", "120 dates"):
            self.assertIn(fragment, text)
        self.assertIn("<td>0.2156</td><td>0.2155</td>", html)

    def test_absent_dates_and_truncated_history_are_distinct_from_a_flat_gap(self):
        for count, expected in ((0, "No signal dates"), (11, "11 signal dates omitted")):
            data = report()
            data["breadth_history"].update(details=[], signal_dates=count, omitted=count)
            html = self.render(data)
            self.assertIn(expected, html)
            self.assertNotIn('class="gap-bar"', html)
            self.assertNotIn("0.00 pp", html)
        data = report()
        history = data["breadth_history"]
        history.update(details=history["details"][3:4], omitted=10)
        html = self.render(data)
        self.assertIn("0.00 pp", html)
        self.assertNotIn('class="gap-right"', html)
        self.assertNotIn('class="gap-left"', html)

    def test_can_coexist_with_recency_and_insufficient_history(self):
        data = report(recent=True)
        data["breadth_review"].update(status="insufficient_evidence", passed=0, failed=0, unknown=12,
                                      checks=dict.fromkeys(range(12)))
        html = self.render(data)
        for fragment in ("Recency weighting", "Prior-session breadth gap", "12 unknown",
                         "Insufficient evidence", "No adjusted sales"):
            self.assertIn(fragment, html)
        self.assertEqual(html.count(".stop-grid{display:grid"), 1)

    def test_reject_inconsistent_chart_inputs_even_outside_displayed_tail(self):
        data = report()
        for edit in ({"gap_pp": float("nan")}, {"gap_pp": 40}, {"feature": -4.1}, {"feature": True},
                     {"as_of": "2025-01-06"}, {"as_of": "20250103"}, {"signal_date": "<img onerror=alert(1)>"},
                     {"measured": False}, {"population": 9}, {"above_sma50": 11}, {"above_sma200": -1}):
            bad = deepcopy(data)
            bad["breadth_history"]["details"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.render(bad)
        for edit in ({"omitted": 2}, {"signal_dates": True}, {"details": data["breadth_history"]["details"][::-1]}):
            bad = deepcopy(data)
            bad["breadth_history"].update(edit)
            with self.assertRaises(ValueError):
                self.render(bad)

    def test_reject_missing_first_adjustment_invalid_brier_or_review(self):
        for field in ("first", "training", "score", "checks"):
            data = report()
            study = data["swing"]["breadth_gap"]
            if field == "first":
                study["training"]["first_adjusted"] = None
            elif field == "training":
                study["training"]["released_dates"] = 105
            elif field == "score":
                sample = study["comparison"]["overall"]["normal"]["all"]
                sample["models"]["breadth"]["profit"]["brier"] = float("inf")
            else:
                data["breadth_review"]["failed"] = 2
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.render(data)
