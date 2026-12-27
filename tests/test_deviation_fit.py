"""Synthetic, independent batch solutions for a date-weighted residual fit."""

import unittest
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction
from random import Random

from stock_pick_lab.deviation_fit import DeviationFit, features
from stock_pick_lab.horizon_learning import score_feature

ZERO = (Decimal(0),) * 3
NAMES = ("sale_rise", "profit")


def numbers(*items):
    return tuple(map(Decimal, items))


def batch_coefficients(dates, column):
    """Rebuild the full weighted design and solve it by Gauss-Jordan elimination."""
    matrix = [[Fraction(0) for _ in range(4)] for _ in range(3)]
    for i, penalty in enumerate((120, 25, 25)):
        matrix[i][i] = Fraction(penalty)
    for rows in dates:
        for row in rows:
            design = tuple(map(Fraction, (1, row[0], row[column + 1])))
            response = Fraction(row[column + 3])
            for i, left in enumerate(design):
                for j, right in enumerate((*design, response)):
                    matrix[i][j] += left * right / len(rows)
    for i in range(3):
        matrix[i] = [value / matrix[i][i] for value in matrix[i]]
        for j in range(3):
            if i != j:
                matrix[j] = [value - matrix[j][i] * factor
                             for value, factor in zip(matrix[j], matrix[i], strict=True)]
    return tuple(row[3] for row in matrix)


def as_decimal(value):
    with localcontext(prec=80):
        return Decimal(value.numerator) / value.denominator


class DeviationFitTests(unittest.TestCase):
    def test_frozen_score_and_two_own_probability_deviations(self):
        score = score_feature(.81, .54)
        prior = {"sale_rise": Decimal(".50"), "profit": Decimal(".45")}
        original = {"sale_rise": Decimal(".91"), "profit": Decimal(".4")}
        self.assertEqual(features(score, original, prior), numbers("2.7", 4, "-.5"))
        original.update(sale_rise=Decimal(".12"), profit=Decimal(0))
        self.assertEqual(features(score, original, prior), numbers("2.7", "-3.8", -4))
        original.update(sale_rise=Decimal(".5" + "0" * 1298 + "1"))
        with localcontext(prec=2, rounding=ROUND_DOWN) as ctx:
            ctx.traps[Inexact] = True
            ctx.clear_flags()
            self.assertEqual(features(score, original, prior)[1], Decimal("1e-1299"))
            self.assertFalse(any(ctx.flags.values()))

    def test_warmup_requires_both_counts_and_each_nonempty_date_has_one_vote(self):
        up = numbers(0, 0, 0, 1, 0)
        down = numbers(0, 0, 0, 0, -1)
        fit = DeviationFit()
        for _ in range(59):
            fit.add_batch([up, up])
            fit.add_batch([down] * 3)
        fit.add_batch([up, up])
        fit.add_batch(iter(()))
        fit.add_batch([down, down])
        self.assertEqual(fit.predict(*ZERO), {"sales": 299, "dates": 120, "eligible": False,
                                              "adjustments": ZERO})
        self.assertIsNone(fit.coefficients())
        second = DeviationFit()
        for _ in range(119):
            second.add_batch([up] * 3)
        self.assertFalse(second.predict(*ZERO)["eligible"])
        exact = DeviationFit()
        for _ in range(60):
            exact.add_batch(iter([up, up]))
            exact.add_batch([down] * 3)
        result = exact.predict(*numbers(4, -3, 2))
        self.assertEqual(result, {"sales": 300, "dates": 120, "eligible": True,
                                  "adjustments": numbers(0, ".25", "-.25")})
        self.assertEqual(exact.coefficients(), {"sale_rise": numbers(".25", 0, 0),
                                                "profit": numbers("-.25", 0, 0)})

    def test_incremental_coefficients_and_predictions_match_fresh_batch_rebuilds(self):
        fit, dates = DeviationFit(), []
        rng = Random(412)
        prior = {"sale_rise": Decimal(".55"), "profit": Decimal(".4")}
        for index in range(147):
            rows = []
            for _ in range((1, 3, 2, 4)[index % 4]):
                score = score_feature(rng.randrange(101) / 100, .46)
                sale = Decimal(rng.randrange(101)) / 100
                profit = Decimal(rng.randrange(101)) / 100
                original = {"sale_rise": sale, "profit": profit}
                rose = rng.randrange(2)
                won = rose * rng.randrange(2)
                rows.append((*features(score, original, prior), rose - sale, won - profit))
            dates.append(rows)
            fit.add_batch(reversed(rows))
            if len(dates) not in (120, 121, 147):
                continue
            expected = [batch_coefficients(dates, column) for column in (0, 1)]
            self.assertEqual(fit.coefficients(), {k: tuple(map(as_decimal, v))
                                                  for k, v in zip(NAMES, expected, strict=True)})
            for args in (ZERO, numbers(-4, "1.205", "-2.17"), numbers(".331", -4, 4)):
                values = [as_decimal(a + b * Fraction(args[0]) + c * Fraction(args[j + 1]))
                          for j, (a, b, c) in enumerate(expected)]
                self.assertEqual(fit.predict(*args)["adjustments"], (Decimal(0), *values))

    def test_collinear_inputs_isolate_targets_and_resist_caller_mutations_and_rounding(self):
        fit = DeviationFit()
        rows = [numbers(-1, -1, 1, ".2", ".5"), numbers(1, 1, -1, "-.1", ".4")] * 2
        with localcontext(prec=2, rounding=ROUND_DOWN) as ctx:
            ctx.traps[Inexact] = True
            ctx.clear_flags()
            for _ in range(120):
                fit.add_batch(rows)
            predicted = fit.predict(*ZERO)
            weights = fit.coefficients()
            self.assertFalse(any(ctx.flags.values()))
        rise = fit.predict(*numbers(0, 1, 0))["adjustments"]
        profit = fit.predict(*numbers(0, 0, 1))["adjustments"]
        self.assertEqual(rise[2], predicted["adjustments"][2])
        self.assertEqual(profit[1], predicted["adjustments"][1])
        self.assertNotEqual(rise[1], predicted["adjustments"][1])
        self.assertNotEqual(profit[2], predicted["adjustments"][2])
        predicted.clear()
        weights.clear()
        self.assertTrue(fit.predict(*ZERO)["eligible"])
        self.assertEqual(set(fit.coefficients()), set(NAMES))

    def test_invalid_batches_do_not_change_support_or_a_cached_solution(self):
        fit = DeviationFit()
        valid = numbers(1, -1, 2, ".3", ".7")
        for _ in range(120):
            fit.add_batch([valid] * 3)
        before = fit.predict(*ZERO)
        for invalid in (None, valid[:4], (*ZERO, True, 0), numbers(0, 0, 0, 1, -2),
                        numbers("sNaN", 0, 0, 0, 0), numbers(0, 5, 0, 0, 0),
                        numbers(0, 0, "-4.1", 0, 0), numbers(0, 0, 0, "1e-2000", 0)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                fit.add_batch(iter((valid, invalid)))
            self.assertEqual(fit.predict(*ZERO), before)
        fit.add_batch([numbers(0, 0, 0, -1, 0)])
        self.assertEqual((fit.sales, fit.dates), (361, 121))
        self.assertNotEqual(fit.predict(*ZERO)["adjustments"], before["adjustments"])

    def test_malformed_predictions_and_probability_inputs_fail_before_warmup(self):
        fit = DeviationFit()
        model = {"sale_rise": Decimal(".5"), "profit": Decimal(".2")}
        for bad in (None, True, .5, Decimal("NaN"), Decimal("Infinity"), Decimal(-5), Decimal("1e-2000")):
            for index in range(3):
                row = list(ZERO)
                row[index] = bad
                with self.subTest(value=bad, column=index), self.assertRaises(ValueError):
                    fit.predict(*row)
        for bad in (None, {}, dict(model, profit=0), dict(model, sale_rise=Decimal("1.01")),
                    dict(model, profit=Decimal("-0.1")), dict(model, profit=Decimal("NaN"))):
            for original, prior in ((model, bad), (bad, model)):
                with self.assertRaises(ValueError):
                    features(Decimal(0), original, prior)
