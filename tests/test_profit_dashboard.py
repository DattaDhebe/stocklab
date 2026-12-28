"""Isolated swing exit comparisons on the funded order dashboard."""

import unittest
from copy import deepcopy
from datetime import date
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.exit_metrics import ExitMetrics
from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def _offer(hold, book, *, early=False, prediction=None, accepted=True, reviewed=True):
    return {
        "annual_positive": accepted, "status": "reviewed" if reviewed else "no_review",
        "hold_net": Fraction(hold), "book_net": None if book is None else Fraction(book),
        "buy": Fraction(100), "prediction": prediction, "prior": None if prediction is None else 0.0,
        "early": early,
    }


def _review(*, empty=False):
    report = _report()
    normal, doubled = ExitMetrics(2023), ExitMetrics(2023)
    normal.add(date(2023, 1, 3), [_offer(-3, 2, early=True, prediction=0.2),
                                  _offer(5, -2, early=True), _offer(6, 6, reviewed=False)])
    normal.add(date(2023, 1, 4), [_offer(-2, None), _offer(4, 4, accepted=False)])
    doubled.add(date(2023, 1, 3), [_offer(-1, None)] if empty else [_offer(-3, 0, early=True)])
    report["profit_review"] = {
        "details": [{"ticker": "HIDDEN_OFFER"}],
        "costs": {name: {"comparison": metrics.report(), "training": "HIDDEN_PATH"}
                  for name, metrics in (("normal", normal), ("doubled", doubled))},
    }
    return report


class ProfitDashboardTests(unittest.TestCase):
    def render(self, report):
        with TemporaryDirectory() as root:
            path = Path(root) / "orders.html"
            snapshot = deepcopy(report)
            write_order_dashboard(report, path)
            self.assertEqual(report, snapshot)
            return path.read_text(encoding="utf-8")

    def test_optional_static_chart_uses_all_dates_and_original_annual_positives(self):
        data = _review()
        page = self.render(data)
        data["profit_review"] = None
        base = self.render(data)
        self.assertNotIn("profit-chart", base)
        self.assertNotIn("HIDDEN_", page)
        self.assertEqual(page.count("<article"), base.count("<article"))
        self.assertEqual(page.split("<script>")[1], base.split("<script>")[1])
        self.assertIn('<section class="profit-chart">', page)
        chart = page.split('<section class="profit-chart">')[1].split("</section>")[0]
        text = " ".join(_Page(chart).text)
        for label in ("Swing exits", "All signal dates", "original annual model", "training years",
                      "isolated simulation", "funded account", "Normal costs", "Doubled costs",
                      "Hold", "Book", "Learned", "3 completed pairs", "1 unresolved",
                      "2 wins", "2 early exits", "1 loss avoided", "1 gain missed",
                      "1 early exit", "3 wins", "66.67%", "100.00%", "0.00%"):
            self.assertIn(label, text)
        self.assertEqual(chart.count('class="profit-bar" aria-hidden="true"'), 6)
        self.assertIn('style="width:66.66667%"', chart)

    def test_win_rates_include_date_weighted_returns_and_model_coverage(self):
        page = self.render(_review())
        chart = page.split('<section class="profit-chart">')[1].split("</section>")[0]
        normal, doubled = chart.split("Doubled costs")
        self.assertIn("Mean return per signal date", normal)
        for value in ("+2.67%", "+2.00%", "+4.33%"):
            self.assertIn(value, normal)
        self.assertIn("Model scored 1 of 2 reviewed pairs", normal)
        self.assertIn("-3.00%", doubled)
        self.assertIn("No scored forecasts", doubled)
        self.assertIn("Learned kept Hold", doubled)

    def test_no_completed_pairs_is_distinct_from_zero_wins(self):
        page = self.render(_review(empty=True))
        doubled = page.split('<section class="profit-chart">')[1].split("Doubled costs")[1].split("</section>")[0]
        self.assertIn("No completed pairs", doubled)
        self.assertIn("1 unresolved", doubled)
        self.assertNotIn("profit-bar", doubled)
        self.assertNotIn("0.00%", doubled)

    def test_inconsistent_counts_leave_no_partial_dashboard(self):
        for change in (
            lambda s: s.update(paired=3.0),
            lambda s: s.update(unresolved_reviewed=0),
            lambda s: s.update(reviewed_pairs=3),
            lambda s: s.update(scored=3),
            lambda s: s.update(scored=0),
            lambda s: s["policies"]["hold"].update(equal_date_return=True),
            lambda s: s["policies"]["learned"].update(equal_date_return=float("nan")),
            lambda s: s["policies"]["book"].update(equal_date_return=None),
            lambda s: s["policies"]["book"].update(completed=2),
            lambda s: s["policies"]["hold"].update(wins=True),
            lambda s: s["policies"]["hold"].update(win_rate_pct=99.0),
            lambda s: s["policies"]["learned"].update(wins=4),
            lambda s: s["policies"]["learned"].update(early_sales=3),
            lambda s: s["policies"]["hold"].update(early_sales=1),
            lambda s: s["effects"]["book"].update(avoided_losses=-1),
            lambda s: s["effects"]["learned"].update(missed_gains=2),
            lambda s: s["policies"].pop("hold"),
        ):
            report = _review()
            change(report["profit_review"]["costs"]["normal"]["comparison"]["all"]["annual_positive"])
            with self.subTest(change=change), TemporaryDirectory() as root:
                path = Path(root) / "orders.html"
                with self.assertRaises(ValueError):
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())
