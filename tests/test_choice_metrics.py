"""Equal date weights, shared unknown outcomes and exact net cash comparisons."""

import json
import unittest
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.choice_metrics import ChoiceMetrics

CHOSEN = ("A", "B", "C")
REFERENCE = ("B", "C", "D")
NO_FILL = (0, None)
FIRST = {"A": (9, False), "B": (-3, True), "C": NO_FILL, "D": (0, True)}
EMPTY = dict.fromkeys(("chosen", "reference", "uniform", "cash"))


class ChoiceMetricsTests(unittest.TestCase):
    def test_all_dates_count_but_only_dates_with_a_choice_are_compared(self):
        metrics = ChoiceMetrics()
        self.assertEqual(metrics.report()["dates"], 0)
        metrics.add({}, (), ())
        metrics.add({"A": None}, ("A",), ("A",))
        metrics.add({"A": (1000, True), "B": NO_FILL}, ("A", "B"), ("B", "A"))
        metrics.add(dict.fromkeys(CHOSEN, (9, True)), CHOSEN, tuple(reversed(CHOSEN)))
        self.assertEqual(metrics.report(), {
            "dates": 4, "listings": 6, "changed_dates": 0, "choice_dates": 0,
            "complete_dates": 0, "incomplete_dates": 0, "mean_cash": EMPTY,
            "winner_frequency": EMPTY, "winner_bounds": None,
        })

    def test_complete_dates_use_equal_weight_per_date_and_keep_zero_slots(self):
        metrics = ChoiceMetrics()
        metrics.add(FIRST, CHOSEN, REFERENCE)
        metrics.add({"A": (-3, True), "B": NO_FILL, "C": (0.0, False), "D": (6, True), "E": (3, False)},
                    CHOSEN, REFERENCE)
        row = metrics.report()
        self.assertEqual((row["dates"], row["listings"], row["changed_dates"]), (2, 9, 2))
        self.assertEqual((row["choice_dates"], row["complete_dates"], row["incomplete_dates"]), (2, 2, 0))
        self.assertEqual(row["mean_cash"], {"chosen": 0.5, "reference": 0.5, "uniform": 1.35, "cash": 0})
        # Uniform success is 3/4 on the first date and 9/10 on the second.
        self.assertEqual(row["winner_frequency"], {"chosen": 0.5, "reference": 0.5, "uniform": 0.825, "cash": 0})
        for name in ("chosen", "reference", "uniform"):
            self.assertEqual(row["winner_bounds"][name], [row["winner_frequency"][name]] * 2)

    def test_averaged_bounds_include_an_unresolved_winner_shared_by_both_lists(self):
        metrics = ChoiceMetrics()
        metrics.add({"A": None, "B": NO_FILL, "C": NO_FILL, "D": NO_FILL}, CHOSEN, ("A", "B", "D"))
        self.assertEqual(metrics.report()["mean_cash"], EMPTY)
        self.assertEqual(metrics.report()["winner_frequency"], EMPTY)
        metrics.add(FIRST, CHOSEN, REFERENCE)
        row = metrics.report()
        self.assertEqual((row["choice_dates"], row["complete_dates"], row["incomplete_dates"]), (2, 1, 1))
        self.assertEqual(row["mean_cash"], {"chosen": 2, "reference": -1, "uniform": 1.5, "cash": 0})
        self.assertEqual(row["winner_frequency"], {"chosen": 1, "reference": 0, "uniform": 0.75, "cash": 0})
        self.assertEqual(row["winner_bounds"], {
            "chosen": [0.5, 1.0], "reference": [0.0, 0.5], "uniform": [0.375, 0.75],
            "chosen_minus_reference": [0.5, 0.5], "chosen_minus_uniform": [0.125, 0.25],
            "reference_minus_uniform": [-0.375, -0.25],
        })

    def test_unsettled_outside_both_lists_excludes_date_from_every_complete_mean(self):
        metrics = ChoiceMetrics()
        metrics.add({"A": NO_FILL, "B": NO_FILL, "C": NO_FILL, "D": None}, CHOSEN, tuple(reversed(CHOSEN)))
        row = metrics.report()
        self.assertEqual((row["changed_dates"], row["complete_dates"], row["incomplete_dates"]), (0, 0, 1))
        self.assertEqual(row["winner_frequency"], EMPTY)
        self.assertEqual(row["mean_cash"], EMPTY)
        self.assertEqual(row["winner_bounds"]["chosen"], [0.0, 0.0])
        self.assertEqual(row["winner_bounds"]["chosen_minus_uniform"], [-0.75, 0.0])

    def test_displayed_decimals_sum_exactly_within_and_across_dates(self):
        metrics = ChoiceMetrics()
        for amount in (0.1, 0.2, -0.3):
            metrics.add({"A": (0.1, True), "B": (0.2, True), "C": (-0.3, True), "D": (amount, False)},
                        CHOSEN, ("D", "B", "C"))
        row = metrics.report()
        self.assertEqual(row["mean_cash"], {"chosen": 0, "reference": -1 / 30, "uniform": 0, "cash": 0})
        row["mean_cash"]["chosen"] = -9
        row["winner_bounds"]["chosen"][0] = -9
        self.assertEqual(metrics.report()["mean_cash"]["chosen"], 0)
        self.assertEqual(metrics.report()["winner_bounds"]["chosen"], [1.0, 1.0])
        json.dumps(metrics.report(), allow_nan=False)

    def test_tied_displayed_cash_can_hide_a_strict_win_or_loss(self):
        metrics = ChoiceMetrics()
        higher = Decimal("1.0000000000000000000000000000000000001")
        pool = {"A": (higher, True), "B": (1, True), "C": (1.0, True), "D": (Decimal(1), True)}
        with localcontext() as context:
            context.prec = 3
            context.traps[Inexact] = True
            metrics.add(pool, CHOSEN, REFERENCE)
            self.assertEqual(metrics.report()["mean_cash"], {"chosen": 1, "reference": 1, "uniform": 1, "cash": 0})
            self.assertEqual(metrics.beats_controls(),
                             {"beats_reference": True, "beats_uniform": True, "beats_cash": True})
            metrics.add(pool, REFERENCE, CHOSEN)
            # Each list now has the same total. Both include the higher receipt
            # on one of two dates, less often than a three-of-four uniform draw.
            self.assertEqual(metrics.beats_controls(),
                             {"beats_reference": False, "beats_uniform": False, "beats_cash": True})

    def test_control_checks_need_complete_choice_dates_and_strictly_positive_differences(self):
        metrics = ChoiceMetrics()
        missing = {"beats_reference": None, "beats_uniform": None, "beats_cash": None}
        self.assertEqual(metrics.beats_controls(), missing)
        metrics.add({"A": (Decimal(1), True)}, ("A",), ("A",))
        metrics.add(dict(FIRST, D=None), CHOSEN, REFERENCE)
        self.assertEqual(metrics.beats_controls(), missing)
        metrics.add(dict.fromkeys(FIRST, (Decimal("0.00"), None)), CHOSEN, REFERENCE)
        self.assertEqual(metrics.beats_controls(), dict.fromkeys(missing, False))
        metrics.add(dict(FIRST, A=(Decimal("-3.0000000000000000000001"), False)), CHOSEN, REFERENCE)
        self.assertEqual(metrics.beats_controls(), dict.fromkeys(missing, False))

    def test_decimal_receipts_reject_nonfinite_unsupported_and_ambiguous_outcomes(self):
        metrics = ChoiceMetrics()
        before = metrics.report()
        for amount in (Decimal("Infinity"), Decimal("-Infinity"), Decimal("NaN"), Decimal("sNaN"),
                       Decimal("1e9999"), Decimal("1e-9999"), Fraction(1, 3), complex(1)):
            for direction in (True, None):
                with self.subTest(amount=amount, direction=direction), self.assertRaises(ValueError):
                    metrics.add(dict(FIRST, A=(amount, direction)), CHOSEN, REFERENCE)
            self.assertEqual(metrics.report(), before)

    def test_invalid_dates_do_not_partially_update_any_totals(self):
        metrics = ChoiceMetrics()
        metrics.add(FIRST, CHOSEN, REFERENCE)
        before = metrics.report()
        for pool, left, right in ((None, (), ()), ([], (), ()), ({}, [], ()), ({}, ("A",), ()),
                                  ({"A": None}, (), ()), ({"A": None}, ("B",), ("A",)),
                                  ({"": None}, ("",), ("",)), (FIRST, CHOSEN, CHOSEN[:2]),
                                  (FIRST, CHOSEN[:2], CHOSEN[:2]), (FIRST, CHOSEN, ("A", "A", "B")),
                                  (FIRST, tuple(FIRST), tuple(FIRST)), (FIRST, list(CHOSEN), REFERENCE),
                                  (FIRST, CHOSEN, ("A", "B", "Z")), (FIRST, CHOSEN, ("A", "B", []))):
            with self.subTest(pool=pool, left=left, right=right), self.assertRaises(ValueError):
                metrics.add(pool, left, right)
            self.assertEqual(metrics.report(), before)
        for bad in (True, 1, (), (1,), [0, False], (1, None), (-1, None), (0, 0), (0, 1),
                    (None, True), ("3", True), (True, False), (float("inf"), True), (float("nan"), False)):
            with self.subTest(outcome=bad), self.assertRaises(ValueError):
                metrics.add(dict(FIRST, E=bad), CHOSEN, REFERENCE)
            self.assertEqual(metrics.report(), before)
