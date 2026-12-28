"""A repeated offer and an unobserved sale are separate sources of uncertainty."""

import unittest
from decimal import Decimal

from stock_pick_lab.choice_replay import _Case


class ChoicePartitionTests(unittest.TestCase):
    def setUp(self):
        self.case = _Case()
        self.outcomes = {"A": (Decimal("-1.5"), True), "B": (0, None),
                         "C": None, "D": (Decimal(2), True)}

    def add(self, index, profit, pool="ABCD", first=()):
        arm = {"pool": tuple(pool), "chosen": tuple(profit), "reference": tuple(pool[:3])}
        choice = {"purchase": arm, "ranking": arm, "after_cut": ()}
        offers = {"direction_first": tuple(pool[:3]), "profit_first": tuple(first)}
        self.case.add(choice, self.outcomes, dict.fromkeys(self.outcomes, "example"), None,
                      index, index + 15, offers)

    def test_refusals_excluded_from_both_bounds_and_rises_can_lose_cash(self):
        self.add(1, "ABC", first="ABC")
        report = self.case.report(100)["overlap"]["profit_first"]
        self.assertEqual(report["first"]["win_bounds_pct"], [0, 50])
        self.assertEqual(report["same"]["rise_bounds_pct"], [50, 100])
        self.assertEqual(report["first"]["mean_net_per_sale"], -1.5)
        self.assertEqual(report["first"]["no_fill"], 1)
        self.assertIsNone(report["repeat"]["rise_bounds_pct"])
        self.assertIsNone(report["different"]["win_bounds_pct"])

    def test_unknown_only_is_unconstrained_and_no_fill_only_is_undefined(self):
        self.add(2, "C", "C", first="C")
        self.add(18, "B", "B")
        report = self.case.report(100)["overlap"]["profit_first"]
        self.assertEqual(report["first"]["rise_bounds_pct"], [0, 100])
        self.assertEqual(report["first"]["win_bounds_pct"], [0, 100])
        self.assertIsNone(report["repeat"]["rise_bounds_pct"])
        self.assertIsNone(report["limited"]["mean_net_per_sale"])

    def test_membership_ignores_order_and_closed_windows_cannot_share_a_session(self):
        self.add(1, "", "")
        self.add(2, "CBA", first="CBA")
        self.add(17, "ADB", first="D")
        self.add(18, "A", "A", first="A")
        stats = self.case.report(100)["overlap"]
        self.assertEqual((stats["qualifying_dates"], stats["disjoint_windows"]), (3, 2))
        groups = stats["profit_first"]
        self.assertEqual([groups[k]["offers"] for k in ("same", "different", "limited")], [3, 3, 1])
        self.assertEqual(groups["first"]["net_cash_completed"], -1)
        self.assertEqual(groups["repeat"]["net_cash_completed"], -1.5)
        self.assertEqual(groups["different"]["net_cash_completed"], .5)
        self.assertEqual(groups["different"]["wins"], 1)
        self.assertEqual(groups["different"]["rises"], 2)

    def test_out_of_list_identity_cannot_be_a_first_offer(self):
        with self.assertRaisesRegex(ValueError, "first offer"):
            self.add(1, "ABC", first="D")
