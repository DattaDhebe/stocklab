"""Show full-pool order quality separately from the fixed shortlist checks."""

import unittest
from copy import deepcopy
from datetime import date

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.order_dashboard import _cash_chart
from tests.test_cash_breakdown import _orders
from tests.test_cash_dashboard import _comparison
from tests.test_cash_metrics import DAY, order
from tests.test_dashboard import _Page


def _window(challenger, day, rows):
    from stock_pick_lab.cash_ordering import CashOrdering

    rows = _orders(rows, challenger)
    metrics = CashMetrics(challenger)
    metrics.add(day, rows, None)
    audit = CashOrdering(challenger)
    audit.add(day, rows, deepcopy(rows))
    return {"scheduled_dates": 1, "states": {"mature": 1}, "normal": metrics.report(),
            "doubled": metrics.report(), "ordering": audit.report()}


def _report(challenger):
    review = _comparison()
    if challenger == "two_stage":
        review.pop("participation")
        review["method"] = "two-stage-cash-v1"
    released = [order(net=-1, direct=3, participation=-1), order("B", 2, -2, 2, 1),
                order("C", 3, None, 4, 0, "unresolved"), order("HIDDEN", None, 4, -1, 3)]
    later = [order(direct=0), order("B", 2, None, -2, -1, "unresolved")]
    for key in ("swing", "positional"):
        review[key].update(released=_window(challenger, DAY, deepcopy(released)),
                           later=_window(challenger, date(2021, 1, 1), deepcopy(later)),
                           status="insufficient_evidence")
    return {challenger + "_cash": review, "context": {"data_kind": "synthetic_or_mixed"}}


class CashOrderingChartTests(unittest.TestCase):
    def test_error_components_keep_support_visible_even_without_mixed_winners(self):
        report = _report("two_stage")
        html, _ = _cash_chart(report, "USD", "two_stage")
        text = " ".join(" ".join(_Page(html).text).split())
        for label in ("Cash forecast errors", "Daily average", "Within date",
                      "3/4 orders scored", "Dates with multiple scores 0 of 1",
                      "No same-day comparison", "Doubled costs"):
            self.assertIn(label, text)
        later = report["two_stage_cash"]["swing"]["later"]["ordering"]
        later["common_errors"]["doubled"]["within_date_rmse"]["direct"] = 12.
        with self.assertRaisesRegex(ValueError, "cash errors"):
            _cash_chart(report, "USD", "two_stage")

    def test_legacy_reports_are_unchanged_and_partial_comparisons_fail(self):
        report = {"participation_cash": _comparison()}
        html, _ = _cash_chart(report, "USD", "participation")
        self.assertNotIn("Full WATCH pool", html)
        report["participation_cash"]["swing"]["later"]["ordering"] = {}
        with self.assertRaises(ValueError):
            _cash_chart(report, "USD", "participation")

    def test_both_models_show_comparable_dates_and_raw_support_without_changing_the_checks(self):
        for key, name in (("participation", "Participation"), ("two_stage", "Two-stage")):
            with self.subTest(challenger=key):
                report = _report(key)
                original = deepcopy(report)
                html, css = _cash_chart(report, "USD", key)
                self.assertEqual(report, original)
                self.assertNotIn("HIDDEN", html)
                fragment = html.split("Full WATCH pool", 1)[1]
                page = _Page(fragment)
                text = " ".join(" ".join(page.text).split())
                for label in ("Earlier", "Later", "Swing", "Positional", "Direct", name, "0.5 is neutral",
                              "4 orders", "1 winner", "2 non-winners", "1 unknown", "0.000", "1.000",
                              "Difference +1.000", "Possible +0.250 to +1.000", "Missed winners 1 of 1",
                              "Leader changed on 1 of 1 scored date", "0 observed · 1 possible",
                              "AUC Unavailable", "Possible 1.000", "Dates with no positive score 1"):
                    self.assertIn(label, text)
                self.assertEqual(fragment.count("Leader changed"), 4)
                self.assertIn('aria-hidden="true"', fragment)
                self.assertIn("cash-order", css)
                self.assertNotRegex(fragment, r"<article|<script|https?:")

    def test_no_orders_and_inconsistent_aggregates(self):
        report = _report("participation")
        later = _window("participation", date(2021, 1, 1), [])
        report["participation_cash"]["positional"]["later"] = later
        html, _ = _cash_chart(report, "USD", "participation")
        self.assertIn("No scored dates", html)
        later["ordering"]["orders"] = 100
        with self.assertRaises(ValueError):
            _cash_chart(report, "USD", "participation")
