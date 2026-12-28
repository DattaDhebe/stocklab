"""Distinguish changes to paired forecast errors from gains on the selected orders."""

import json
import unittest
from datetime import timedelta
from decimal import Decimal

from stock_pick_lab.cash_metrics import CashMetrics
from tests.test_cash_metrics import DAY, order, sample


class CashDecisionTests(unittest.TestCase):
    def test_no_predictions_without_an_order_and_no_partial_date_on_rejection(self):
        stats = CashMetrics()
        with self.assertRaisesRegex(ValueError, "unsized"):
            stats.add(DAY, [order(), order("B", 2, status="unallocated")], None)
        self.assertEqual(stats.report()["dates"], 0)

    def test_lower_error_can_drop_a_winner_and_select_a_loss(self):
        stats = CashMetrics()
        rows = [order(net=1, direct=20, participation=0),
                order("B", 2, -1, -30, 1), order("C", 3, 5, 35, 5),
                order("D", None, 100, -1, 1)]
        stats.add(DAY, rows, None)
        result = stats.report()
        checks = result["checks"]
        self.assertTrue(checks["lower_date_rmse"]["direct"])
        self.assertFalse(checks["positive_difference"])
        self.assertFalse(result["passed"])
        self.assertEqual(checks["missing"], [])
        changes = result["changes"]
        self.assertEqual(changes["both"], 1)
        self.assertEqual(changes["neither"], 0)
        self.assertEqual(changes["added"]["net_cash"], -1)
        self.assertEqual(changes["removed"]["net_cash"], 1)
        self.assertEqual(result["difference"]["net_cash"], -2)
        self.assertEqual(changes["changed_dates"], 1)
        self.assertEqual(changes["worse_dates"], 1)
        self.assertEqual(changes["better_dates"], 0)
        json.dumps(result, allow_nan=False)

    def test_completed_sales_remain_visible_with_a_missing_sale_on_both_lists(self):
        stats = CashMetrics()
        stats.add(DAY, [order(net=9), order("B", 2, -6), order("C", 3, status="unresolved")], None)
        result = stats.report()
        candidate = result["participation"]
        self.assertIsNone(candidate["profit_factor"])
        self.assertIsNone(candidate["net_cash"])
        observed = candidate["observed_sales"]
        self.assertEqual((observed["completed"], observed["wins"], observed["win_rate_pct"]), (2, 1, 50))
        self.assertEqual(observed["wilson_95_pct"], [9.4531, 90.5469])
        self.assertEqual((observed["net_cash"], observed["expectancy"], observed["profit_factor"]), (3, 1.5, 1.5))
        self.assertFalse(result["checks"]["observed_profit_factor_above_1_5"])
        self.assertIn("missing_outcome", result["checks"]["missing"])
        self.assertIsNone(result["passed"])
        self.assertEqual(result["changes"]["both"], 3)
        self.assertEqual(result["changes"]["changed_dates"], 0)
        self.assertEqual(result["difference"]["cash_per_date"], 0)

    def test_churn_reconciles_zero_orders_missing_and_incomplete_dates(self):
        stats = CashMetrics()
        new = order(status="unallocated", direct=-1)
        new["forecasts"] = None
        old = order("B", 2, participation=-1, status="unfilled")
        stats.add(DAY, [new, old], None)
        report = stats.report()
        changes = report["changes"]
        self.assertEqual(changes["added"]["unallocated"], 1)
        self.assertEqual(changes["removed"]["unfilled"], 1)
        self.assertEqual(changes["unchanged_cash_dates"], 1)
        self.assertEqual(changes["added"]["net_cash"], 0)
        self.assertIsNone(report["direct"]["observed_sales"]["expectancy"])
        self.assertIsNone(report["checks"]["observed_profit_factor_above_1_5"])
        self.assertIn("inactive_participation", report["checks"]["missing"])
        unknown = order("B", 2, participation=0, status="unresolved")
        stats.add(DAY + timedelta(days=1), [unknown], None)
        changes = stats.report()["changes"]
        self.assertEqual(changes["unknown_cash_dates"], 1)
        self.assertEqual(changes["removed"]["unresolved"], 1)
        self.assertIsNone(changes["removed"]["net_cash"])
        self.assertIsNone(stats.report()["checks"]["positive_difference"])
        pending = stats.report(incomplete=True)
        self.assertIsNone(pending["changes"]["added"]["net_cash"])
        self.assertIn("incomplete_schedule", pending["checks"]["missing"])

    def test_order_outside_the_first_three_cannot_suppress_the_pair(self):
        stats = CashMetrics()
        extra = order("D", None, status="unresolved")
        extra["selected"] = extra["forecasts"] = None
        stats.add(DAY, [*sample(), extra], None)
        report = stats.report()
        self.assertTrue(report["passed"])
        self.assertEqual(report["full_pool"]["missing_forecast"], 1)
        self.assertEqual(report["changes"]["unknown_selection"], 0)
        self.assertEqual(report["changes"]["better_dates"], 1)
        self.assertTrue(all(report["checks"]["lower_date_rmse"].values()))

    def test_known_subsets_and_missing_selection_are_never_reported_as_full(self):
        stats = CashMetrics()
        self.assertIn("no_mature_dates", stats.report()["checks"]["missing"])
        unknown = order()
        unknown["selected"] = unknown["forecasts"] = None
        stats.add(DAY, [unknown, order("B", 2, 3, -1, 1)], None)
        result = stats.report()
        self.assertEqual(result["changes"]["added"]["observed_net_cash"], 3)
        self.assertIsNone(result["changes"]["added"]["net_cash"])
        self.assertEqual(result["changes"]["unknown_selection"], 1)
        self.assertEqual(result["changes"]["unknown_cash_dates"], 1)
        self.assertIn("missing_forecast", result["checks"]["missing"])
        self.assertIsNone(result["passed"])

    def test_tiny_difference_in_profit_factor_is_checked_before_display(self):
        stats = CashMetrics()
        stats.add(DAY, sample(Decimal("3.00000000000000000001"), -2), None)
        report = stats.report()
        self.assertEqual(report["participation"]["observed_sales"]["profit_factor"], 1.5)
        self.assertTrue(report["checks"]["observed_profit_factor_above_1_5"])
        self.assertTrue(report["passed"])
