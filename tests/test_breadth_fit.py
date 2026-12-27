"""Reconstruct a dated two-feature correction from synthetic observations."""

import unittest
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.breadth_fit import BreadthFit
from stock_pick_lab.horizon_learning import PriorSales

START = date(2020, 2, 29)
DAY = timedelta(days=1)
ZERO = Decimal(0)


def row(x, gap, rise, profit):
    return tuple(map(Decimal, (x, gap, rise, profit)))


def reconstruct(history, x, gap):
    """Solve both full penalized normal equations directly by row reduction."""
    matrix = [[Fraction(p if i == j else 0) for j in range(5)] for i, p in enumerate((120, 25, 25))]
    for batch in history:
        for sample in batch:
            values = [Fraction(1), *map(Fraction, sample)]
            for i, equation in enumerate(matrix):
                for j, value in enumerate(values):
                    equation[j] += values[i] * value / len(batch)
    for i, equation in enumerate(matrix):
        pivot = equation[i]
        for j in range(5):
            equation[j] /= pivot
        for k, other in enumerate(matrix):
            if k != i:
                scale = other[i]
                for j in range(5):
                    other[j] -= scale * equation[j]
    inputs = [1, Fraction(x), Fraction(gap)]
    forecasts = [sum(matrix[i][target] * inputs[i] for i in range(3)) for target in (3, 4)]
    with localcontext(prec=80, rounding=ROUND_HALF_EVEN):
        return (ZERO, *(Decimal(v.numerator) / v.denominator for v in forecasts))


class BreadthFitTests(unittest.TestCase):
    def test_exact_rebuild_across_releases_and_detached_predictions(self):
        model = BreadthFit()
        history = []
        saved = []
        for i in range(127):
            release = START + (i * 5 + i % 2) * DAY
            batch = [row((i + j) % 9 - 4, (i * 2) % 9 - 4, ("-.73", ".29", ".18")[j],
                         (".05", "-.27", ".46")[(i + j) % 3]) for j in range(2 + i % 2)]
            history.append(batch)
            model.add_batch(release, reversed(batch))
            if i in (119, 126):
                for x, gap in ((Decimal(".293"), Decimal("-2.75")), (Decimal(-4), Decimal(4))):
                    observed = model.predict(release + DAY, x, gap)
                    self.assertTrue(observed["eligible"])
                    expected = reconstruct(history, x, gap)
                    self.assertEqual(observed["score"], expected)
                    self.assertTrue(all(type(v) is Decimal for v in observed["score"]))
                    saved.append((observed, expected))
        for record, expected in saved:
            self.assertEqual(record["score"], expected)

    def test_zero_gap_recovers_spaced_forecast_even_at_nonzero_prediction_gap(self):
        model, baseline = BreadthFit(), PriorSales()
        for i in range(120):
            batch = [row(-4, 0, ".31", "-.19"), row(4, 0, ".08", ".07"), row(1, 0, "-.17", ".47")]
            model.add_batch(START + i * DAY, batch)
            baseline.add_batch(batch)
        for x in (Decimal(-4), ZERO, Decimal("1.234567890123456789")):
            expected = baseline.predict(x)["score"]
            for gap in (Decimal(-4), ZERO, Decimal(4)):
                self.assertEqual(model.predict(date.max, x, gap)["score"], expected)

    def test_both_support_thresholds_and_empty_releases(self):
        for dates, sales in ((119, 300), (120, 299), (120, 300)):
            model = BreadthFit()
            for i in range(dates):
                n = 2 + int(i < sales - 2 * dates)
                model.add_batch(START + i * DAY, [row(0, 0, ".5", "-.25")] * n)
            model.add_batch(START + dates * DAY, [])
            active = (dates, sales) == (120, 300)
            expected = (ZERO, Decimal(".25"), Decimal("-.125")) if active else (ZERO,) * 3
            self.assertEqual((model.dates, model.sales), (dates, sales))
            self.assertEqual(model.predict(date.max, ZERO, ZERO),
                             {"sales": sales, "dates": dates, "eligible": active, "score": expected})

    def test_equal_date_mass_collinearity_and_host_arithmetic(self):
        a, b = BreadthFit(), BreadthFit()
        groups = [[row(i % 9 - 4, i % 9 - 4, ".17", "-.13")] * 3 for i in range(120)]
        expected = reconstruct(groups, Decimal(-2), Decimal(4))
        with localcontext(prec=3, rounding=ROUND_DOWN) as context:
            context.traps[Inexact] = True
            context.clear_flags()
            for i, batch in enumerate(groups):
                a.add_batch(START + i * DAY, batch)
                b.add_batch(START + i * DAY, iter(batch * (1 + i % 3)))
            self.assertNotEqual(a.sales, b.sales)
            for model in (a, b):
                self.assertEqual(model.predict(date.max, Decimal(-2), Decimal(4))["score"], expected)
            self.assertFalse(any(context.flags.values()))

    def test_bad_batch_never_changes_mass_or_time(self):
        model = BreadthFit()
        good = row(1, ".1", ".5", "-.6")
        model.add_batch(START, [good])
        tomorrow = START + DAY
        before = model.predict(tomorrow, ZERO, ZERO)
        for invalid in (None, [good, None], [good, good[:3]], [good, list(good)], [good, (0, *good[1:])],
                        [good, row(0, ".100000000000000001", 0, 0)], [good, row(0, "sNaN", 0, 0)],
                        [row(0, -5, 0, 0)], [row(5, 0, 0, 0)], [row(0, 0, "1.01", 0)],
                        [row(0, 0, 0, "-1.01")], [row(0, 0, "Infinity", 0)], [row(0, 0, 0, "NaN")]):
            with self.subTest(batch=invalid), self.assertRaises(ValueError):
                model.add_batch(tomorrow, invalid)
            self.assertEqual(model.predict(tomorrow, ZERO, ZERO), before)
        model.add_batch(tomorrow, [good, row(-1, ".100", 0, 0)])
        self.assertEqual((model.sales, model.dates), (3, 2))

    def test_strict_release_cutoff_and_valid_prediction_inputs_even_in_warmup(self):
        model = BreadthFit()
        model.add_batch(START, [row(0, -4, 1, -1)])
        model.add_batch(START + DAY, [])
        for bad in (None, START, START - DAY, START + DAY, str(date.max), datetime(2021, 1, 1)):
            with self.assertRaises(ValueError):
                model.predict(bad, ZERO, ZERO)
            with self.assertRaises(ValueError):
                model.add_batch(bad, [])
        for bad in (1, True, None, Decimal("NaN"), Decimal("Infinity"), Decimal("4.01"), Decimal(-5)):
            for features in ((ZERO, bad), (bad, ZERO)):
                with self.assertRaises(ValueError):
                    model.predict(date.max, *features)
