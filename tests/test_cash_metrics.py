"""Synthetic, preselected shortlists with no live or historical observations."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from math import sqrt

from stock_pick_lab.cash_metrics import CashMetrics

DAY = date(2020, 1, 1)


def order(ticker="A", rank=1, net=10, direct=2, participation=10, status="completed"):
    return {
        "ticker": ticker, "rank": rank, "quantity": int(status != "unallocated"),
        "status": status, "net": Decimal(net) if status == "completed" else None,
        "forecasts": {"zero": Decimal(0), "mean": Decimal(1), "conditional": Decimal(-1),
                      "direct": Decimal(direct), "participation": Decimal(participation)},
        "selected": {"direct": rank is not None and Decimal(direct) > 0,
                     "participation": rank is not None and Decimal(participation) > 0},
    }


def sample(profit=10, loss=-1):
    return [order(net=profit, participation=profit),
            order("B", 2, loss, 1, "0.1"), order("C", 3, -5, 1, -5)]


class CashMetricTests(unittest.TestCase):
    def test_equal_date_mse_before_root_and_order_bias(self):
        stats = CashMetrics()
        stats.add(DAY, [order(net=6, participation=3)], 0.04)
        stats.add(DAY + timedelta(days=1),
                  [order(participation=10), order("B", 2, participation=10),
                   order("C", 3, participation=10), order("D", None, participation=15)], -0.01)
        result = stats.report()
        top = result["top_3"]
        self.assertEqual((top["scored"], top["scored_dates"]), (4, 2))
        scores = top["models"]["participation"]
        self.assertAlmostEqual(scores["date_rmse"], sqrt(9 / 2))
        self.assertEqual((scores["order_rmse"], scores["bias"]), (1.5, -0.75))
        full = result["full_pool"]["models"]["participation"]
        self.assertAlmostEqual(full["date_rmse"], sqrt((9 + 25 / 4) / 2))
        self.assertAlmostEqual(full["order_rmse"], sqrt(34 / 5))
        self.assertEqual(full["bias"], 0.4)
        self.assertEqual(result["benchmark"], {"available": 2, "missing": 0, "mean_return_pct": 1.5})
        self.assertEqual(result["participation"]["selected"], 4)
        self.assertIsNone(stats.passed())  # No losses, hence no defined profit factor.
        json.dumps(result, allow_nan=False)

    def test_full_sample_and_zero_cash_dates_keep_original_ranks(self):
        stats = CashMetrics()
        stats.add(DAY, [*sample(), order("D", None, 5000)], None)
        stats.add(DAY + timedelta(days=1), [], 0.12)
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            result = stats.report()
        self.assertTrue(stats.passed())
        self.assertTrue(result["passed"])
        self.assertEqual(result["dates"], 2)
        self.assertEqual(result["benchmark"], {"available": 1, "missing": 1, "mean_return_pct": None})
        candidate = result["participation"]
        self.assertEqual([candidate[key] for key in ("selected", "completed", "wins")], [2, 2, 1])
        self.assertEqual(candidate["win_rate_pct"], 50)
        self.assertEqual(candidate["wilson_95_pct"], [9.4531, 90.5469])
        self.assertEqual(candidate["profit_factor"], 10)
        self.assertEqual(candidate["expectancy"], 4.5)
        self.assertEqual(candidate["net_cash"], 9)
        self.assertEqual(candidate["cash_per_date"], 4.5)
        self.assertEqual(result["direct"]["net_cash"], 4)
        self.assertEqual(result["difference"]["cash_per_date"], 2.5)
        self.assertEqual(result["difference"]["uncertainty"]["reason"], "insufficient_dates")
        self.assertIsNone(stats.passed(incomplete=True))
        omitted = stats.report(incomplete=True)
        self.assertIsNone(omitted["passed"])
        self.assertIsNone(omitted["participation"]["net_cash"])
        self.assertIsNone(omitted["difference"]["cash_per_date"])
        self.assertIsNone(omitted["difference"]["uncertainty"])
        self.assertEqual(result, stats.report())

    def test_stressed_forecasts_cannot_reselect_or_replace_orders(self):
        stats = CashMetrics()
        first = order(direct=-3, participation=0, status="unfilled")
        second = order("B", 2, status="unallocated")
        third = order("C", 3, 80)
        first["selected"] = second["selected"] = {"direct": False, "participation": True}
        second["forecasts"] = None
        third["selected"] = {"direct": True, "participation": False}
        stats.add(DAY, [first, second, third, order("D", None, 500)], None)
        result = stats.report()
        scores = result["top_3"]
        self.assertEqual((scores["orders"], scores["positive_quantity"], scores["scored"]), (3, 2, 2))
        self.assertEqual(scores["missing_forecast"], 0)
        self.assertAlmostEqual(scores["models"]["direct"]["order_rmse"], sqrt((9 + 78**2) / 2))
        side = result["participation"]
        self.assertEqual((side["selected"], side["unallocated"], side["unfilled"]), (2, 1, 1))
        self.assertEqual((side["net_cash"], side["completed"], side["expectancy"]), (0, 0, None))
        self.assertEqual(result["difference"]["cash_per_date"], -80)
        self.assertIsNone(stats.passed())

    def test_shared_unknown_only_cancels_in_paired_difference(self):
        for included in (True, False):
            with self.subTest(included=included):
                stats = CashMetrics()
                unknown = order(status="unresolved", participation=int(included))
                stats.add(DAY, [unknown, order("B", 2, -5, 3, -5)], None)
                result = stats.report()
                difference = result["difference"]
                self.assertEqual(difference["shared_unresolved"], int(included))
                self.assertEqual(difference["matched_dates"], int(included))
                self.assertEqual(difference["cash_per_date"], 5 if included else None)
                self.assertIsNone(result["direct"]["net_cash"])
                self.assertEqual(result["participation"]["net_cash"], None if included else 0)
                self.assertEqual(result["top_3"]["scored"], 1)
                self.assertIsNone(stats.passed())

    def test_equal_counts_of_different_unresolved_orders_do_not_cancel(self):
        stats = CashMetrics()
        stats.add(DAY, [order(direct=0, status="unresolved"),
                        order("B", 2, participation=0, status="unresolved")], None)
        delta = stats.report()["difference"]
        self.assertEqual((delta["shared_unresolved"], delta["matched_dates"]), (0, 0))
        self.assertIsNone(delta["net_cash"])
        self.assertEqual(delta["uncertainty"]["reason"], "missing_pair")

    def test_missing_scores_and_outcomes_overlap_without_imputation(self):
        stats = CashMetrics()
        rows = [order(), order("B", 2, status="unresolved"), order("C", 3, status="unresolved")]
        for row in rows[:2]:
            row["selected"] = row["forecasts"] = None
        stats.add(DAY, rows, 0.05)
        result = stats.report()
        scores = result["top_3"]
        self.assertEqual((scores["missing_forecast"], scores["missing_outcome"]), (2, 2))
        self.assertEqual((scores["scored"], scores["scored_dates"]), (0, 0))
        self.assertTrue(all(model["date_rmse"] is None for model in scores["models"].values()))
        for key in ("participation", "direct"):
            self.assertEqual(result[key]["unknown_selection"], 2)
            self.assertIsNone(result[key]["net_cash"])
        self.assertIsNone(result["difference"]["cash_per_date"])
        self.assertIsNone(stats.passed())

    def test_comparisons_precede_rounding_and_require_all_controls(self):
        for net, passed in [(3, False), ("3.0000000000000000000001", True)]:
            stats = CashMetrics()
            stats.add(DAY, sample(net, -2), None)
            self.assertEqual(stats.report()["participation"]["profit_factor"], 1.5)
            self.assertIs(stats.passed(), passed)
        for delta, passed in [(0, False), ("0.0000000000000000001", True)]:
            stats = CashMetrics()
            rows = sample()
            for row in rows:
                row["forecasts"]["mean"] = row["forecasts"]["participation"]
            rows[0]["forecasts"]["mean"] += Decimal(delta)
            stats.add(DAY, rows, 0.01)
            scores = stats.report()["top_3"]["models"]
            self.assertEqual(scores["mean"]["date_rmse"], scores["participation"]["date_rmse"])
            self.assertIs(stats.passed(), passed)

    def test_date_weighting_and_positive_difference_are_both_required(self):
        for same in (True, False):
            stats = CashMetrics()
            stats.add(DAY, [order(direct=6)], None)
            rows = [order("B", 1, 10, 10, 13), order("C", 2, -1, 1, 2), order("D", 3, -1, 1, -4)]
            if same:
                rows[-1]["selected"]["direct"] = False
            stats.add(DAY + timedelta(days=1), rows, None)
            scores = stats.report()["top_3"]["models"]
            self.assertGreater(scores["participation"]["order_rmse"], scores["direct"]["order_rmse"])
            self.assertLess(scores["participation"]["date_rmse"], scores["direct"]["date_rmse"])
            self.assertIs(stats.passed(), not same)

    def test_inactive_lists_and_empty_sample(self):
        stats = CashMetrics()
        empty = stats.report()
        self.assertIsNone(empty["passed"])
        self.assertIsNone(empty["direct"]["net_cash"])
        rows = sample()
        for row in rows:
            row["selected"]["direct"] = False
        stats.add(DAY, rows, None)
        self.assertIsNone(stats.passed())
        self.assertEqual(stats.report()["direct"]["active_dates"], 0)

    def test_block_intervals_are_paired_by_signal_date(self):
        stats = CashMetrics()
        for index in range(80):
            stats.add(DAY + timedelta(days=index), sample(), None)
        result = stats.report()["difference"]
        self.assertEqual(result["matched_dates"], 80)
        self.assertEqual(result["net_cash"], 400)
        blocks = result["uncertainty"]["blocks"]
        self.assertEqual([b["length"] for b in blocks], [5, 10, 20])
        self.assertTrue(all(b["lower"] == b["upper"] == 5 for b in blocks))

    def test_invalid_dates_rows_or_ambiguity_do_not_partially_count(self):
        stats = CashMetrics()
        for invalid in ({"rank": 1}, {"rank": True}, {"rank": 4}, {"rank": None},
                        {"ticker": "A"}, {"net": Decimal("NaN")}, {"quantity": 0},
                        {"status": "unfilled"}, {"forecasts": {"direct": 1}}, {"selected": {}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                stats.add(DAY, [order(), {**order("B", 2), **invalid}], None)
        with self.assertRaises(ValueError):
            stats.add(DAY, sample(), float("inf"))
        stats.add(DAY, sample(), None)
        for day in (DAY, DAY - timedelta(days=1)):
            with self.assertRaises(ValueError):
                stats.add(day, sample(), None)
        self.assertEqual(stats.report()["top_3"]["orders"], 3)
