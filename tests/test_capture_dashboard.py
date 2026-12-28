"""Display settled winners independently of funded account selections."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def _sample(retained, removed, added, vetoed):
    wins = retained + removed + added + vetoed

    def arm(n):
        return {"captured": n, "missed": wins - n, "capture_pct": 100 * n / wins if wins else None}

    # Settled gains and unknown outcomes outside the annual positives stay out of both denominators.
    counts = {"retained": retained, "removed": removed, "added": added, "both_vetoed": vetoed,
              "original_rejection": 13, "abstained": 7}
    rows = {k: {"wins": n, "completed": n + 1, "unresolved": 1, "ticker": "HIDDEN_OFFER"}
            for k, n in counts.items()}
    return {"winner_capture": {"eligible_wins": wins, "unresolved": 4, "by_decision": rows,
                               "refit": arm(retained + removed), "feedback": arm(retained + added)}}


def _review():
    report = _report()
    report["feedback_review"] = {"details": "HIDDEN_STUDY"}
    for name, normal, doubled in (
        ("swing", _sample(2, 3, 1, 2), _sample(0, 2, 0, 0)),
        ("positional", _sample(0, 0, 1, 2), _sample(0, 0, 0, 0)),
    ):
        report[name] = {"positive_feedback": {"comparison": {"normal": normal, "doubled": doubled}}}
    return report


class CaptureDashboardTests(unittest.TestCase):
    def render(self, report):
        with TemporaryDirectory() as root:
            path = Path(root) / "orders.html"
            snapshot = deepcopy(report)
            write_order_dashboard(report, path)
            self.assertEqual(report, snapshot)
            return path.read_text(encoding="utf-8")

    def test_independent_winners_in_both_horizons_and_costs_are_static_and_optional(self):
        data = _review()
        page = self.render(data)
        data["feedback_review"] = None
        base = self.render(data)
        self.assertNotIn("capture-chart", base)
        self.assertNotIn("HIDDEN_", page)
        self.assertEqual(page.count("<article"), base.count("<article"))
        self.assertEqual(page.split("<script>")[1], base.split("<script>")[1])
        text = " ".join(_Page(page).text)
        for label in ("Which profitable offers passed?", "All signal dates", "positive return after costs",
                      "funded account", "Swing", "Positional", "Normal costs", "Doubled costs",
                      "8 winners", "4 unresolved", "Refit", "Feedback", "5 captured · 3 missed",
                      "3 captured · 5 missed", "62.50%", "37.50%", "1 added · 3 removed", "33.33%"):
            self.assertIn(label, text)
        self.assertIn('style="width:62.50000%"', page)
        self.assertIn('style="width:37.50000%"', page)

    def test_no_winners_is_distinct_from_missing_every_winner(self):
        chart = self.render(_review()).split('<section class="capture-chart">')[1].split("</section>")[0]
        self.assertEqual(chart.count("Unavailable"), 2)
        self.assertEqual(chart.count("No settled winners"), 1)
        self.assertIn("0 captured · 2 missed", chart)
        self.assertIn(">0.00%<", chart)
        self.assertIn(">100.00%<", chart)
        self.assertNotIn("0 captured · 0 missed", chart)
        self.assertEqual(chart.count('class="capture-bar"'), 6)

    def test_corrupt_summaries_leave_no_partial_file(self):
        for change in (
            lambda row: row.update(eligible_wins=8.0),
            lambda row: row.update(unresolved=3),
            lambda row: row["feedback"].update(capture_pct=37.51),
            lambda row: row["refit"].update(captured=True),
            lambda row: row["feedback"].update(missed=0),
            lambda row: row["by_decision"]["added"].update(wins=-1),
            lambda row: row["by_decision"]["removed"].update(completed=2),
            lambda row: row["by_decision"]["retained"].update(wins=1),
            lambda row: row["by_decision"]["both_vetoed"].update(unresolved="HIDDEN_INPUT"),
            lambda row: row["by_decision"].pop("added"),
        ):
            report = _review()
            change(report["swing"]["positive_feedback"]["comparison"]["normal"]["winner_capture"])
            with self.subTest(change=change), TemporaryDirectory() as root:
                path = Path(root) / "orders.html"
                with self.assertRaises(ValueError):
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())

    def test_no_winners_cannot_be_displayed_as_zero_percent(self):
        data = _review()
        item = data["positional"]["positive_feedback"]["comparison"]["doubled"]["winner_capture"]
        for misleading in (0, False, float("nan")):
            item["refit"]["capture_pct"] = misleading
            with self.subTest(value=misleading), self.assertRaises(ValueError):
                self.render(data)
