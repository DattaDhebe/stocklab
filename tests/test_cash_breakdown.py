"""Equal-date error contributions and reconciled frozen selections."""

import json
import unittest
from copy import deepcopy
from datetime import timedelta
from decimal import Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.cash_metrics import CashMetrics
from tests.test_cash_metrics import DAY, order, sample


def _orders(rows, challenger):
    """Use the same underlying prices and frozen decisions for either experiment."""
    for row in rows:
        for field in ("forecasts", "selected"):
            if row[field] is not None:
                row[field][challenger] = row[field].pop("participation")
    return rows


class CashBreakdownTests(unittest.TestCase):
    def test_components_use_all_paired_orders_per_date_in_each_population(self):
        for name in ("participation", "two_stage"):
            with self.subTest(challenger=name):
                stats = CashMetrics(challenger=name)
                # On day one the changes in squared error are -9 for a sale,
                # +4 for a refusal and +8 for another sale outside the shortlist.
                rows = [order(net=5, direct=2, participation=5), order("B", 2, None, 0, 2, "unfilled"),
                        order("C", 3, status="unresolved"), order("D", None, 1, 2, 4)]
                stats.add(DAY, _orders(rows, name), None)
                stats.add(DAY + timedelta(days=1), _orders([order(net=2, direct=2, participation=3)], name), None)
                stats.add(DAY + timedelta(days=2), _orders([order(status="unresolved")], name), None)
                report = stats.report()
                top, pool = report["top_3"], report["full_pool"]
                self.assertEqual(top["mse_change"], {
                    "completed": -1.75, "unfilled": 1, "total": -.75, "scored": {"completed": 2, "unfilled": 1}})
                self.assertEqual(pool["mse_change"], {
                    "completed": 1 / 3, "unfilled": 2 / 3, "total": 1, "scored": {"completed": 3, "unfilled": 1}})
                for scores in (top, pool):
                    self.assertEqual(scores["scored_dates"], 2)
                    models = scores["models"]
                    self.assertAlmostEqual(scores["mse_change"]["total"],
                                           models[name]["date_rmse"]**2 - models["direct"]["date_rmse"]**2)
                self.assertTrue(report["checks"]["lower_date_rmse"]["direct"])
                self.assertIn("unknown_" + name + "_cash", report["checks"]["missing"])
                self.assertIsNone(report["passed"])
                json.dumps(report, allow_nan=False)

    def test_absent_pairs_remain_unknown_and_absent_dispositions_contribute_zero(self):
        stats = CashMetrics()
        missing = order()
        missing["forecasts"] = None
        unsized = order("B", 2, status="unallocated")
        unsized["forecasts"] = None
        stats.add(DAY, [missing, unsized, order("C", 3, status="unresolved")], None)
        self.assertEqual(stats.report()["top_3"]["mse_change"], {
            "completed": None, "unfilled": None, "total": None, "scored": {"completed": 0, "unfilled": 0}})
        stats.add(DAY + timedelta(days=1), [order(direct=4, participation=1, status="unfilled")], None)
        self.assertEqual(stats.report(incomplete=True)["top_3"]["mse_change"], {
            "completed": 0, "unfilled": -15, "total": -15, "scored": {"completed": 0, "unfilled": 1}})

    def test_shared_unknown_cancels_only_in_difference_and_observed_cash_stays_visible(self):
        stats = CashMetrics(challenger="two_stage")
        rows = [order(net=7), order("B", 2, 6, -1, 1), order("C", 3, -2, 1, 0)]
        stats.add(DAY, _orders(rows, "two_stage"), None)
        shared = [order(status="unresolved"), order("B", 2, status="unfilled"),
                  order("C", 3, status="unallocated")]
        shared[-1]["forecasts"] = None
        stats.add(DAY + timedelta(days=1), _orders(shared, "two_stage"), None)
        report = stats.report()
        changes = report["changes"]
        self.assertEqual(changes["both"], 4)
        self.assertEqual(changes["shared"], {"orders": 4, "completed": 1, "unfilled": 1, "unresolved": 1,
                                             "unallocated": 1, "observed_net_cash": 7, "net_cash": None})
        self.assertEqual((changes["added"]["net_cash"], changes["removed"]["net_cash"]), (6, -2))
        for side, net in (("two_stage", 13), ("direct", 5)):
            self.assertEqual(report[side]["selected"], 5)
            self.assertEqual(report[side]["observed_sales"]["net_cash"], net)
            self.assertIsNone(report[side]["net_cash"])
        self.assertEqual(report["difference"]["cash_per_date"], 4)
        self.assertIsNone(report["passed"])
        self.assertNotIn("participation", json.dumps(report))
        unknown = order()
        unknown["selected"] = unknown["forecasts"] = None
        stats.add(DAY + timedelta(days=2), [unknown], None)
        result = stats.report()
        self.assertIsNone(result["difference"]["cash_per_date"])
        for group in ("shared", "added", "removed"):
            self.assertIsNone(result["changes"][group]["net_cash"])

    def test_exact_sign_and_frozen_decisions_survive_display_rounding(self):
        stats = CashMetrics(challenger="two_stage")
        rows = [order(net=1, direct="2.00000000000000000001", participation=2),
                order("B", 2, "0.00000000000000000001", 0, "0.00000000000000000001")]
        stats.add(DAY, _orders(rows, "two_stage"), None)
        with localcontext(prec=3) as ctx:
            ctx.traps[Inexact] = True
            result = stats.report()
        models = result["top_3"]["models"]
        self.assertEqual(models["direct"]["date_rmse"], models["two_stage"]["date_rmse"])
        self.assertLess(result["top_3"]["mse_change"]["total"], 0)
        self.assertTrue(result["checks"]["lower_date_rmse"]["direct"])
        self.assertTrue(result["checks"]["positive_difference"])
        self.assertEqual(result["difference"]["net_cash"], 1e-20)
        self.assertEqual(result["direct"]["net_cash"], result["two_stage"]["net_cash"])
        self.assertEqual(result["changes"]["shared"]["net_cash"], 1)
        self.assertEqual(result["changes"]["added"]["orders"], 1)
        self.assertIsNone(stats.report(incomplete=True)["changes"]["shared"]["net_cash"])

    def test_acceptance_requires_strictly_positive_cash_even_when_displayed_totals_tie(self):
        for name in ("participation", "two_stage"):
            for sale, passed in (("-1e-20", True), ("0", False), ("1e-20", False)):
                with self.subTest(challenger=name, removed_sale=sale):
                    stats = CashMetrics(name)
                    rows = sample()
                    rows[-1] = order("C", 3, sale, 1, 0)
                    stats.add(DAY, _orders(rows, name), None)
                    result = stats.report()
                    self.assertEqual(result["direct"]["net_cash"], result[name]["net_cash"])
                    self.assertEqual(result["changes"]["removed"]["completed"], 1)
                    self.assertIs(result["checks"]["positive_difference"], passed)
                    self.assertIs(stats.passed(), passed)

    def test_challenger_names_and_forecasts_cannot_be_mixed(self):
        for bad in ("direct", "two-stage", None, True, []):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                CashMetrics(challenger=bad)
        for name, other in (("two_stage", "participation"), ("participation", "two_stage")):
            stats = CashMetrics(name)
            for field in ("forecasts", "selected"):
                rows = _orders(sample(), name)
                rows[-1][field][other] = rows[-1][field].pop(name)
                with self.subTest(field=field), self.assertRaises(ValueError):
                    stats.add(DAY, rows, None)
                self.assertEqual(stats.report()["dates"], 0)
            stats.add(DAY, _orders(sample(), name), None)
            self.assertTrue(stats.passed())
            self.assertEqual(stats.report()[name]["net_cash"], 9)

    def test_inconsistent_counts_cash_or_error_totals_are_rejected_before_display(self):
        base = CashMetrics()
        base.add(DAY, sample(), None)
        for key in ("selected", "completed", "unresolved", "unknown_selection"):
            stats = deepcopy(base)
            stats._lists["direct"].counts[key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                stats.report()
        for target in ("cash", "difference", "error"):
            stats = deepcopy(base)
            correction = Fraction(1, 10**48)
            if target == "cash":
                stats._changes.cash["shared"] += correction
            elif target == "difference":
                stats._differences[0] += correction
            else:
                stats._pool.date_mse["direct"] += correction
            with self.subTest(target=target), self.assertRaises(ValueError):
                stats.report()
