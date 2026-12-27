"""Hand-calculated corrections on synthetic prior sales."""

import math
import unittest
from copy import deepcopy
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext

from stock_pick_lab.horizon_learning import PriorSales, revise, score_feature
from stock_pick_lab.horizons import freeze_horizons
from tests.test_horizon_model import fixed, models, watch

ZERO = (Decimal(0),) * 3


def numbers(*values):
    return tuple(Decimal(v) for v in values)


def forecast(**changes):
    bundle = models()
    bundle["models"]["swing"].update(changes)
    row = dict(watch(), ticker="XTKS:007.A", issuer="A")
    return freeze_horizons(bundle, [row], [row["ticker"]])[0]["swing"]


class PriorSalesTests(unittest.TestCase):
    def test_support_counts_nonempty_dates_and_sales_separately(self):
        row = numbers(0, 1, 1, 1)
        for dates, count in ((119, 3), (120, 2)):
            book = PriorSales()
            book.add_batch(iter(()))
            for _ in range(dates):
                book.add_batch([row] * count)
            before = book.predict(Decimal(0))
            self.assertEqual(before, {"eligible": False, "sales": dates * count, "dates": dates,
                                      "offset": ZERO, "score": ZERO})
            book.add_batch([])
            self.assertEqual(book.predict(Decimal(0)), before)
            book.add_batch([row] * 60)
            self.assertTrue(book.predict(Decimal(0))["eligible"])
            self.assertEqual(before["offset"], ZERO)

    def test_exact_support_boundary_and_equal_date_mass(self):
        book = PriorSales()
        for _ in range(60):
            book.add_batch([numbers(0, 4, 1, 0)] * 2)
            book.add_batch(numbers(0, -2, 0, -1) for _ in range(3))
        expected = numbers(".5", ".25", "-.25")
        result = book.predict(Decimal(-4))
        self.assertEqual(result, {"eligible": True, "sales": 300, "dates": 120,
                                  "offset": expected, "score": expected})
        book.add_batch([])
        self.assertEqual(book.predict(Decimal(4)), result)

    def test_intercept_and_slope_use_the_whole_within_date_distribution(self):
        # The penalized matrix is [[240,120],[120,265]]. For sale rise the
        # right side [6.24,5.58] yields an intercept of .02 and slope of .012.
        low, high = numbers(0, ".115", ".0575", "-.0575"), numbers(2, ".093", ".0465", "-.0465")
        for rows in ((low, high) * 2, (high, low) * 5):
            book = PriorSales()
            for _ in range(120):
                book.add_batch(iter(rows))
            for value, expected in ((0, numbers(".04", ".02", "-.02")), (2, numbers(".088", ".044", "-.044")),
                                    (-1, numbers(".016", ".008", "-.008"))):
                result = book.predict(Decimal(value))
                self.assertEqual(result["offset"], numbers(".052", ".026", "-.026"))
                self.assertEqual(result["score"], expected)
                self.assertTrue(all(type(v) is Decimal for v in result["score"] + result["offset"]))

    def test_constant_nonzero_score_and_cancellation_do_not_depend_on_host_precision(self):
        rows = [numbers(1, "1e200", 0, 0), numbers(1, 3, 1, -1), numbers(1, "-1e200", 0, 0)]
        with localcontext(prec=3, rounding=ROUND_DOWN) as context:
            context.clear_flags()
            context.traps[Inexact] = True
            book = PriorSales()
            for _ in range(120):
                book.add_batch(reversed(rows))
            result = book.predict(Decimal(1))
            self.assertEqual(result["offset"][0], Decimal(".5"))
            self.assertFalse(any(context.flags.values()))
        # With x=1, det=20400 and the gross correction is (3000+14400)/det.
        self.assertAlmostEqual(float(result["score"][0]), 29 / 34)
        self.assertAlmostEqual(float(result["score"][1]), 29 / 102)
        self.assertAlmostEqual(float(result["score"][2]), -29 / 102)

    def test_bad_rows_leave_no_partial_date(self):
        book = PriorSales()
        good = numbers(0, 1, 1, -1)
        before = book.predict(Decimal(0))
        for bad in ((.1, *ZERO), numbers(0, 0, 0), numbers(0, 0, 0, "Infinity"), numbers(0, "NaN", 0, 0), None):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                book.add_batch(iter((good, bad)))
            self.assertEqual(book.predict(Decimal(0)), before)
        for invalid in (0, True, Decimal("NaN"), Decimal("Infinity")):
            with self.assertRaises(ValueError):
                book.predict(invalid)


class ForecastRevisionTests(unittest.TestCase):
    def test_feature_uses_decimal_spelling_before_clipping(self):
        for p, prior, expected in ((1, 0, 4), (0, 1, -4), (.45, .4, ".5"), (.1, .4, -3), (.3, .3, 0)):
            self.assertEqual(score_feature(p, prior), Decimal(expected))
        self.assertLess(score_feature(.4, math.ulp(0.)), 4)
        for bad in (True, -.01, 1.1, math.nan, math.inf, ".5"):
            for args in ((bad, .5), (.5, bad)):
                with self.assertRaises(ValueError):
                    score_feature(*args)

    def test_zero_correction_preserves_exact_judgments_across_display_ties(self):
        for row in (
            forecast(sale_rise=fixed(math.nextafter(.5, 0)), sale_rise_weight=.4),
            forecast(profit=fixed(math.nextafter(.4, 1)), profit_weight=.1),
            forecast(profit=fixed(.4), sale_rise=fixed(.2)),
            forecast(profit=fixed(.4)), forecast(profit=fixed(.3)),
            forecast(profit=fixed(.5), sale_rise=fixed(.5)),
            forecast(profit=fixed(.5), profit_weight=1e-300),
        ):
            before = deepcopy(row)
            with localcontext(prec=2, rounding=ROUND_DOWN) as context:
                context.clear_flags()
                context.traps[Inexact] = True
                actual = revise(row, ZERO)
                self.assertFalse(any(context.flags.values()))
            self.assertEqual(actual, {"gross": Decimal(str(row["expected_gross"])),
                                      "profit": Decimal(row["profit_probability_exact"]),
                                      "sale_rise": Decimal(row["sale_rise_probability_exact"]),
                                      "judgment": row["judgment"]})
            self.assertEqual(row, before)

    def test_adjustments_follow_gross_rise_profit_order_and_reapply_original_gate(self):
        row = forecast()
        for rise, profit, q, p, reason in (
            ("-.1", ".05", ".5", ".5", "kept"),
            ("-.11", 0, ".49", ".45", "below_half"),
            (1, "-.05", 1, ".4", "at_prior"),
            (1, -1, 1, 0, "below_prior"),
            (-1, 1, 0, 1, "profit_above_sale_rise"),
            ("-.5", "-.25", ".1", ".2", "profit_above_sale_rise"),
        ):
            actual = revise(row, numbers(3, rise, profit))
            self.assertEqual(actual, {"gross": Decimal("2.98"), "sale_rise": Decimal(q),
                                      "profit": Decimal(p), "judgment": reason})

    def test_abstentions_missing_values_and_nonfinite_inputs_never_become_probabilities(self):
        row = forecast()
        for bad in (dict(row, profit_probability_exact=None), dict(row, sale_rise_probability_exact="sNaN"),
                    dict(row, expected_gross=None), dict(row, profit_prior=1.1), {}):
            with self.assertRaises(ValueError):
                revise(bad, ZERO)
        for bad in ((0, 0, 0), ZERO[:2], numbers(0, "NaN", 0)):
            with self.assertRaises(ValueError):
                revise(row, bad)
