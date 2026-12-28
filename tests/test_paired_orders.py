"""Independent frozen lists and exact paper sales, without a model or data source."""

import json
import unittest
from datetime import date, datetime, timedelta
from fractions import Fraction

from stock_pick_lab.paired_orders import PairedOrders
from stock_pick_lab.validation import paired_uncertainty

A, B, C, D, E = ("XLON:" + s for s in ("A.L", "B", "C", "D", "007"))
FIRST = date(2024, 12, 23)
SECOND = date(2024, 12, 24)
NEXT = date(2025, 1, 3)
UNKNOWN = {"status": "unresolved", "net": None, "principal": None}
REFUSED = {"status": "unfilled", "net": None, "principal": None}


def sale(net, principal=100):
    return {"status": "completed", "net": Fraction(net), "principal": Fraction(principal)}


class PairedOrderTests(unittest.TestCase):
    def setUp(self):
        self.pair = PairedOrders()

    def test_equal_weight_per_sale_then_per_date_and_preserve_the_joint_subset(self):
        self.pair.add(FIRST, [A, B, E], [B, C, D], {A: sale(10), B: sale(-20, 400), C: sale(60, 300),
                                                     D: sale(10), E: sale(0, 500)})
        self.pair.add(SECOND, [D], [A], {D: sale(10), A: sale(40)})
        first_year = self.pair.report()["by_signal_year"]["2024"]
        price, order, diff = (first_year[k] for k in ("price", "order", "difference"))
        self.assertEqual((first_year["dates"], first_year["common_places"]), (2, 1))
        self.assertEqual((price["selected_places"], price["completed"], price["unfilled"]), (4, 4, 0))
        self.assertEqual((price["mean_net_cash"], order["mean_net_cash"], diff["mean_net_cash"]), (0, 45, 45))
        self.assertFalse(price["positive_mean_net_cash"])
        self.assertAlmostEqual(price["mean_return_pct"], 35 / 6)
        self.assertAlmostEqual(order["mean_return_pct"], 145 / 6)
        self.assertAlmostEqual(diff["mean_return_pp"], 55 / 3)
        self.assertEqual(price["mean_principal_weighted_return_pct"], 4.5)
        self.assertEqual(diff["mean_principal_weighted_return_pp"], 18.625)
        self.assertAlmostEqual(price["mean_win_pct"], 200 / 3)
        self.assertAlmostEqual(order["mean_win_pct"], 250 / 3)
        self.assertAlmostEqual(diff["mean_win_pp"], 50 / 3)
        self.assertTrue(self.pair.report()["all_years_positive"])

        self.pair.add(NEXT, [], [], {})
        report = self.pair.report()
        total = report["overall"]
        self.assertEqual(report["by_signal_year"]["2024"], first_year)
        self.assertEqual(total["paired_sales"], first_year["paired_sales"])
        self.assertEqual(total["paired_sales"]["difference"], diff)
        self.assertEqual((total["dates"], total["paired_sales"]["dates"]), (3, 2))
        self.assertEqual(total["price"]["empty_dates"], 1)
        self.assertEqual(total["difference"]["mean_net_cash"], 30)
        self.assertIsNone(total["price"]["mean_win_pct"])
        self.assertIsNone(total["difference"]["mean_win_pp"])
        self.assertIsNone(total["difference"]["mean_return_pp"])
        self.assertFalse(report["all_years_positive"])
        json.dumps(report, allow_nan=False)

    def test_common_unknowns_cancel_for_cash_only_even_on_reordered_lists(self):
        self.pair.add(FIRST, [A, B], [B, A], {A: UNKNOWN, B: sale(3)})
        self.pair.add(SECOND, [A, C], [D, A], {A: UNKNOWN, C: sale(-7), D: sale(5)})
        result = self.pair.report()
        total = result["overall"]
        self.assertEqual((total["changed_dates"], total["membership_changed_dates"], total["common_places"]),
                         (2, 1, 3))
        self.assertEqual(total["reorder_only_dates"], 1)
        for side in ("price", "order"):
            arm = total[side]
            self.assertEqual((arm["sale_dates"], arm["return_dates"], arm["unresolved"]), (2, 0, 2))
            self.assertIsNone(arm["mean_net_cash"])
            self.assertIsNone(arm["positive_mean_net_cash"])
            self.assertIsNone(arm["mean_return_pct"])
        diff = total["difference"]
        self.assertEqual((diff["cash_dates"], diff["mean_net_cash"]), (2, 6))
        self.assertTrue(diff["positive_mean_net_cash"])
        self.assertIsNone(diff["mean_return_pp"])
        self.assertEqual(total["paired_sales"]["dates"], 0)
        self.assertIsNone(total["paired_sales"]["difference"]["mean_net_cash"])
        self.assertFalse(result["all_years_positive"])

    def test_unmatched_unknown_blocks_full_difference_and_preserves_other_arm(self):
        self.pair.add(FIRST, [A], [B], {A: sale(1), B: sale(4)})
        self.pair.add(SECOND, [A], [B], {A: UNKNOWN, B: sale(2)})
        total = self.pair.report()["overall"]
        self.assertEqual(total["difference"]["cash_dates"], 1)
        self.assertIsNone(total["difference"]["mean_net_cash"])
        self.assertIsNone(total["difference"]["mean_win_pp"])
        self.assertEqual(total["order"]["mean_net_cash"], 3)
        self.assertEqual(total["order"]["mean_win_pct"], 100)
        self.assertEqual(total["paired_sales"]["difference"]["mean_net_cash"], 3)
        self.pair.add(NEXT, [A], [B], {A: UNKNOWN, B: UNKNOWN})
        self.assertIsNone(self.pair.report()["by_signal_year"]["2025"]["difference"]["mean_net_cash"])

    def test_empty_and_refused_places_contribute_zero_cash_and_no_imaginary_sales(self):
        blank = self.pair.report()
        self.assertEqual(blank["by_signal_year"], {})
        self.assertFalse(blank["all_years_positive"])
        self.assertIsNone(blank["overall"]["difference"]["mean_net_cash"])
        self.pair.add(FIRST, [], [], {})
        self.pair.add(SECOND, [C, D], [A, D], {C: REFUSED, A: sale(5), D: REFUSED})
        total = self.pair.report()["overall"]
        self.assertEqual((total["price"]["mean_net_cash"], total["order"]["mean_net_cash"]), (0, 2.5))
        self.assertEqual(total["difference"]["mean_net_cash"], 2.5)
        self.assertEqual(total["paired_sales"]["dates"], 0)
        self.assertIsNone(total["difference"]["mean_return_pp"])

    def test_partial_sales_with_refusals_keep_cash_but_exclude_the_whole_date_from_return_pairs(self):
        self.pair.add(FIRST, [A, B], [A, C], {A: sale(4), B: REFUSED, C: sale(10)})
        self.pair.add(SECOND, [D, E], [E, A], {D: sale(2), E: sale(3), A: REFUSED})
        self.pair.add(NEXT, [A], [B], {A: sale(1), B: sale(2)})
        result = self.pair.report()
        total = result["overall"]
        self.assertEqual([total[k] for k in ("price_only_complete", "order_only_complete",
                                             "neither_complete", "both_complete")], [1, 1, 0, 1])
        self.assertEqual(total["paired_sales"]["dates"], 1)
        self.assertEqual(total["paired_sales"]["difference"]["mean_return_pp"], 1)
        self.assertEqual(total["difference"]["mean_net_cash"], 3)
        for arm in ("price", "order"):
            self.assertEqual((total[arm]["sale_dates"], total[arm]["return_dates"]), (3, 2))
            self.assertIsNone(total[arm]["mean_return_pct"])
            self.assertIsNone(total[arm]["mean_win_pct"])
        self.assertIsNone(total["difference"]["mean_return_pp"])

    def test_uncertainty_uses_the_exact_daily_difference_and_requires_all_pairs(self):
        small = Fraction(1, 10**20)
        for i in range(80):
            self.pair.add(FIRST + timedelta(days=i), [A], [B], {A: sale(1), B: sale(1 + small * i)})
            if i == 78:
                self.assertEqual(self.pair.report()["overall"]["return_uncertainty"]["reason"], "insufficient_dates")
        interval = self.pair.report()["overall"]["return_uncertainty"]
        expected = paired_uncertainty([float(small * i / 100) for i in range(80)], [0.] * 80)
        self.assertEqual({k: interval[k] for k in expected}, expected)
        self.assertEqual((interval["minimum_dates"], interval["maximum_dates"]), (80, 10_000))
        self.assertIn("circular", interval["method"])
        withheld = self.pair.report(incomplete_window=True)["overall"]
        self.assertEqual(withheld["return_uncertainty"]["reason"], "incomplete_window")
        self.assertIsNone(withheld["return_uncertainty"]["blocks"])
        self.assertIsNone(withheld["return_uncertainty"]["mean_excess"])
        self.assertEqual(withheld["difference"], self.pair.report()["overall"]["difference"])
        self.assertEqual(self.pair.report()["overall"]["return_uncertainty"], interval)
        with self.assertRaises(ValueError):
            self.pair.report(incomplete_window=1)
        self.pair.add(FIRST + timedelta(days=80), [A, B], [A, C], {A: sale(1), B: REFUSED, C: sale(3)})
        incomplete = self.pair.report()["overall"]["return_uncertainty"]
        self.assertEqual((incomplete["reason"], incomplete["missing"]), ("missing_pair", 1))
        self.assertIsNone(incomplete["blocks"])
        self.assertIsNone(incomplete["mean_excess"])

    def test_signs_and_deltas_use_exact_amounts_and_require_every_year_to_pass(self):
        tiny = Fraction(1, 10**50)
        self.pair.add(FIRST, [A], [B], {A: sale(5), B: sale(5 + tiny)})
        positive = self.pair.report()
        self.assertTrue(positive["all_years_positive"])
        self.assertEqual(positive["overall"]["difference"]["mean_net_cash"], float(tiny))
        self.assertEqual(positive["overall"]["difference"]["mean_return_pp"], float(tiny))
        self.pair.add(NEXT, [C], [D], {C: sale(-1), D: sale(-tiny)})
        report = self.pair.report()
        self.assertFalse(report["all_years_positive"])
        self.assertTrue(report["overall"]["order"]["positive_mean_net_cash"])
        self.assertTrue(report["overall"]["difference"]["positive_mean_net_cash"])
        self.assertFalse(report["by_signal_year"]["2025"]["order"]["positive_mean_net_cash"])

    def test_offsetting_dates_keep_the_exact_point_estimate_even_if_the_resampling_inputs_round(self):
        tiny = Fraction(1, 10**50)
        self.pair.add(FIRST, [A], [B], {A: sale(0), B: sale(1)})
        self.pair.add(SECOND, [A], [B], {A: sale(0), B: sale(tiny - 1)})
        report = self.pair.report()
        self.assertTrue(report["all_years_positive"])
        self.assertEqual(report["overall"]["difference"]["mean_return_pp"], float(tiny / 2))
        self.assertEqual(report["overall"]["return_uncertainty"]["mean_excess"], float(tiny / 200))

    def test_validation_precedes_mutation_and_venue_is_bound_across_dates(self):
        self.pair.add(FIRST, [A], [A], {A: REFUSED})
        original = self.pair.report()
        for day, names in ((FIRST, []), (datetime(2025, 1, 1), []), (SECOND, [A, A]),
                           (SECOND, [A, B, C, D]), (SECOND, (A,)), (SECOND, [None]),
                           (SECOND, ["ABC"]), (SECOND, ["XNAS:A"]), (SECOND, ["XLON:a"])):
            with self.subTest(day=day, names=names), self.assertRaises(ValueError):
                self.pair.add(day, list(names), names, {name: REFUSED for name in names})
        with self.assertRaises(ValueError):
            self.pair.add(SECOND, [A], [], {A: REFUSED})
        for outcomes in ({}, {A: sale(1), B: REFUSED}, {A: None}, {A: {**UNKNOWN, "metadata": 1}},
                         {A: {**REFUSED, "net": 0}}, {A: {**UNKNOWN, "principal": Fraction(1)}},
                         {A: {**UNKNOWN, "status": "pending"}}, {A: {**sale(0), "net": 1.0}},
                         {A: {**sale(1), "principal": 100}}, {A: sale(0, 0)}, {A: sale(0, -1)}):
            with self.subTest(outcomes=outcomes), self.assertRaises(ValueError):
                self.pair.add(SECOND, [A], [A], outcomes)
        self.assertEqual(self.pair.report(), original)
        self.pair.add(SECOND, [A], [A], {A: sale(1)})
        self.assertEqual(self.pair.report()["overall"]["dates"], 2)
