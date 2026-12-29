"""Daily cash errors on the shortlist, the full pool and the pool sized at both costs."""

import unittest
from copy import deepcopy
from datetime import timedelta
from decimal import Inexact, localcontext
from math import hypot, sqrt

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.cash_ordering import CashOrdering, checked_ordering
from stock_pick_lab.cash_replay import _errors
from tests.test_cash_breakdown import _orders
from tests.test_cash_metrics import DAY, order


def _window(*dates, challenger="participation"):
    audit = CashOrdering(challenger)
    books = {cost: CashMetrics(challenger) for cost in ("normal", "doubled")}
    for i, pair in enumerate(dates):
        day = DAY + timedelta(days=i)
        a, b = (_orders(deepcopy(batch), challenger) for batch in pair)
        books["normal"].add(day, a, None)
        books["doubled"].add(day, b, None)
        audit.add(day, a, b[::-1])
    return {"ordering": audit.report(), "states": {"mature": len(dates)},
            **{cost: book.report() for cost, book in books.items()}}


class CashErrorPartsTests(unittest.TestCase):
    def test_lower_total_error_can_conceal_worse_differentiation_between_stocks(self):
        # The first date's direct errors are +2 and +2. The other model has
        # +1 and -1. On the second date both miss a single refusal by +4.
        pair = [order(net=1, direct=3, participation=2), order("B", 2, -1, 1, -2)]
        single = [order(status="unfilled", direct=4, participation=4)]
        for name in ("participation", "two_stage"):
            window = _window((pair, pair), (single, single), challenger=name)
            common = checked_ordering(window, name)["common_errors"]
            for cost, comparison in common.items():
                case = window[cost]
                for group in ("top_3", "full_pool"):
                    scores = case[group]
                    self.assertEqual((scores["scored"], scores["scored_dates"], scores["multi_order_dates"]),
                                     (3, 2, 1))
                    for model in scores["models"].values():
                        self.assertAlmostEqual(hypot(model["level_rmse"], model["within_date_rmse"]),
                                               model["date_rmse"])
                    brief = _errors(scores)
                    self.assertEqual({k: brief[k] for k in comparison}, comparison)
                self.assertEqual(comparison["level_rmse"]["direct"], sqrt(10))
                self.assertEqual(comparison["within_date_rmse"]["direct"], 0)
                self.assertEqual(comparison["level_rmse"][name], sqrt(8))
                self.assertEqual(comparison["within_date_rmse"][name], sqrt(.5))
                self.assertEqual(comparison["date_rmse"][name], sqrt(8.5))
                self.assertTrue(case["checks"]["lower_date_rmse"]["direct"])

    def test_positive_size_defines_membership_before_forecasts_or_outcomes_are_available(self):
        a = [order(net=4, direct=7), order("B", None, 0, 50), order("C", 2, 0, 10, status="unresolved"),
             order("D", None, 0, 1, status="unfilled")]
        b = deepcopy(a)
        b[1].update(quantity=0, forecasts=None, net=None, status="unallocated")
        b[2]["forecasts"] = None
        a[3]["forecasts"] = None
        window = _window((a, b))
        ranking = checked_ordering(window, "participation")
        self.assertEqual((ranking["unscored_dates"], ranking["orders"]), (1, 0))
        normal, doubled = (ranking["common_errors"][key] for key in ("normal", "doubled"))
        for row in (normal, doubled):
            self.assertEqual(row["positive_quantity"], 3)
            self.assertEqual((row["missing_forecast"], row["missing_outcome"]), (1, 1))
        self.assertEqual((normal["scored"], normal["multi_order_dates"]), (1, 0))
        self.assertEqual(normal["level_rmse"]["direct"], 3)
        self.assertEqual(normal["within_date_rmse"]["direct"], 0)
        self.assertEqual((doubled["scored"], doubled["multi_order_dates"]), (2, 1))
        self.assertEqual(doubled["level_rmse"]["direct"], 2)
        self.assertEqual(doubled["within_date_rmse"]["direct"], 1)
        self.assertEqual(window["normal"]["full_pool"]["models"]["direct"]["level_rmse"], 26.5)
        self.assertEqual(window["doubled"]["top_3"]["multi_order_dates"], 0)

    def test_empty_and_unobserved_dates_provide_no_zero_error(self):
        gap = [order(status="unresolved")]
        window = _window(([], []), (gap, gap))
        report = checked_ordering(window, "participation")
        for item in report["common_errors"].values():
            self.assertEqual((item["positive_quantity"], item["scored_dates"], item["multi_order_dates"]), (1, 0, 0))
            for key in ("date_rmse", "level_rmse", "within_date_rmse"):
                self.assertEqual(set(item[key].values()), {None})

    def test_nearly_equal_errors_do_not_cancel_on_a_large_bias(self):
        a = [order(net=0, direct="10000000000000000.01"), order("B", 2, 0, "10000000000000000.03")]
        with localcontext(prec=3) as ctx:
            ctx.traps[Inexact] = True
            window = _window((a, a))
            result = checked_ordering(window, "participation")
        self.assertEqual(result["common_errors"]["doubled"]["within_date_rmse"]["direct"], .01)

    def test_invalid_support_or_error_components_are_rejected_even_on_a_subset(self):
        a = [order(), order("B", 2, 1), order("C", 3, 0)]
        b = deepcopy(a)
        b[-1].update(quantity=0, forecasts=None, net=None, status="unallocated")
        window = _window((a, b))
        checked_ordering(window, "participation")
        for key, value in (("multi_order_dates", True), ("multi_order_dates", 0), ("positive_quantity", 3),
                           ("missing_forecast", 1), ("scored_dates", 0), ("scored", 1),
                           ("level_rmse.direct", -1.), ("level_rmse.mean", float("nan")),
                           ("date_rmse.zero", None), ("within_date_rmse.direct", 100.)):
            with self.subTest(key=key, value=value):
                changed = deepcopy(window)
                row = changed["ordering"]["common_errors"]["normal"]
                if "." in key:
                    name, model = key.split(".")
                    row[name][model] = value
                else:
                    row[key] = value
                with self.assertRaises(ValueError):
                    checked_ordering(changed, "participation")
