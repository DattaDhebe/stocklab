"""Synthetic tests for date-weighted exit decisions with frozen annual fits."""

import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Inexact, localcontext
from math import fsum, inf, nan

from stock_pick_lab.exit_learning import ExitLearning

START = date(2021, 1, 1)
DAY = timedelta(days=1)
ZERO = (0.,) * 7


def record(model, signal, rows, *, terminal=None):
    model.begin(signal)
    model.observe(terminal or signal + 15 * DAY, rows)


def train(dates=120, pairs=300, outcomes=(-.03, .01)):
    model = ExitLearning()
    for i in range(dates):
        n = pairs // dates + (i < pairs % dates)
        record(model, START + i * DAY, [(ZERO, outcomes[i % len(outcomes)])] * n)
    model.begin(date(2022, 1, 1))
    return model


class ExitLearningTests(unittest.TestCase):
    def test_unavailable_breadth_withholds_every_review_on_the_signal_date(self):
        model = ExitLearning()
        record(model, START, [(ZERO, .1), (None, None)])
        model.begin(date(2022, 1, 1))
        row = model.report()["annual"]["2022"]
        self.assertEqual((row["withheld_dates"], row["withheld_pairs"], row["pairs"]), (1, 2, 0))
        self.assertIsNone(model.prior)

    def test_all_seven_slopes_satisfy_the_date_weighted_normal_equations(self):
        model = ExitLearning()
        points = []
        for i in range(120):
            batch = []
            for k in range(2 + i % 2):
                inputs = tuple(((i * i + 3 * k + 11) % p - p // 2) / p for p in (3, 5, 7, 11, 13, 17, 19))
                outcome = ((i + k) % 13 - 5) / 100
                batch.append((inputs, outcome))
            record(model, START + i * DAY, batch)
            points.extend((features, y, 1 / len(batch)) for features, y in batch)
        model.begin(date(2022, 1, 1))
        beta = model.report()["annual"]["2022"]["coefficients"]
        self.assertEqual(len(beta), 8)
        errors = [((1., *x), (model.predict(x) - y) * weight) for x, y, weight in points]
        for j, coefficient in enumerate(beta):
            residual = fsum(row[j] * error for row, error in errors)
            self.assertAlmostEqual(residual, -25 * coefficient if j else 0., places=13)
        self.assertAlmostEqual(model.prior, fsum(y * w for _, y, w in points) / 120)

    def test_thresholds_count_whole_dates_and_require_gains_and_losses(self):
        for dates, pairs, labels, blocked in (
            (119, 300, (-.03, .01), ["insufficient_dates"]),
            (120, 299, (-.03, .01), ["insufficient_pairs"]),
            (120, 300, (.01, 0), ["no_deterioration"]),
            (120, 300, (-.01, 0), ["no_improvement"]),
            (120, 300, (0,), ["no_improvement", "no_deterioration"]),
            (120, 300, (-.03, .01), []),
        ):
            with self.subTest(dates=dates, pairs=pairs, labels=labels):
                model = train(dates, pairs, labels)
                row = model.report()["annual"]["2022"]
                self.assertEqual((row["dates"], row["pairs"]), (dates, pairs))
                self.assertEqual(row["blocked_by"], blocked)
                self.assertEqual(row["supported"], not blocked)
                expected = None if blocked else -.01
                self.assertEqual(model.prior, expected)
                self.assertEqual(model.predict((3.,) * 7), expected)
                self.assertEqual(row["coefficients"], None if blocked else [expected, *ZERO])
                json.dumps(model.report(), allow_nan=False)

    def test_date_weights_free_intercept_duplicate_slopes_and_exact_zero(self):
        # Equal mass on x=-1 and x=1, even though the positive dates have
        # three observations each and the negative dates have only two.
        # With two identical columns each slope is 120 * .03 / (2*120 + 25).
        model = ExitLearning()
        for i in range(120):
            x = -1 if i % 2 else 1
            features = (x, x, 1, 0, 0, 0, 0)
            rows = [(features, -.01 + .03 * x)] * (3 if x == 1 else 2)
            record(model, START + i * DAY, rows)
        model.begin(date(2022, 2, 1))
        self.assertAlmostEqual(model.prior, -.01)
        self.assertAlmostEqual(model.predict((1, 1, -3, 3, 3, 3, 3)), -.01 + 2 * 3.6 / 265)
        self.assertAlmostEqual(model.predict(ZERO), -.01)
        # A balanced design must not spuriously activate a strictly positive decision.
        model = train(outcomes=(-.03, .03))
        self.assertEqual(model.predict(ZERO), 0.)

    def test_average_products_within_dates_and_independent_freezing(self):
        model = ExitLearning()
        reverse = ExitLearning()
        plus, minus = (3., *ZERO[1:]), (-3., *ZERO[1:])
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            for i in range(120):
                rows = [(minus, -.02), (ZERO, 0.), (plus, .02)]
                record(model, START + i * DAY, rows)
                record(reverse, START + i * DAY, rows[::-1])
                rows.clear()
            for learner in (model, reverse):
                learner.begin(date(2022, 1, 1))
                self.assertEqual(learner.predict(ZERO), 0.)
                self.assertAlmostEqual(learner.predict(plus), 3 * (120 * .04) / (120 * 6 + 25))
            self.assertEqual(model.report(), reverse.report())
        model.observe(date(2022, 2, 1), [(ZERO, 1.)])
        reverse.observe(date(2022, 2, 1), [(ZERO, -1.)])
        for learner in (model, reverse):
            learner.begin(date(2022, 12, 30))
            self.assertEqual(learner.predict(ZERO), 0.)
            learner.observe(date(2023, 1, 31), [])
            learner.begin(date(2023, 2, 1))
        self.assertGreater(model.predict(ZERO), 0.)
        self.assertLess(reverse.predict(ZERO), 0.)

    def test_terminal_cutoff_strict_date_quarantine_and_no_empty_dates(self):
        model = ExitLearning()
        for i in range(119):
            record(model, START + i * DAY, [(ZERO, -.02), (ZERO, 0.), (ZERO, .02)])
        record(model, date(2021, 8, 1), [(ZERO, 1.), (ZERO, None), (ZERO, -.01)])
        record(model, date(2021, 9, 1), [])
        record(model, date(2021, 12, 17), [(ZERO, .24)], terminal=date(2022, 1, 1))
        model.begin(date(2022, 5, 1))
        self.assertIsNone(model.predict(ZERO))
        result = model.report()["annual"]["2022"]
        self.assertEqual((result["dates"], result["pairs"]), (119, 357))
        self.assertEqual((result["withheld_dates"], result["withheld_pairs"], result["unresolved_pairs"]),
                         (1, 3, 1))
        self.assertEqual((result["empty_dates"], result["deferred_dates"]), (1, 1))
        self.assertEqual(result["last_terminal"], str(START + 133 * DAY))
        model.observe(date(2022, 6, 1), [])
        model.begin(date(2023, 1, 1))
        self.assertEqual(model.prior, .002)
        report = model.report()["annual"]
        self.assertEqual(report["2022"], result)
        self.assertEqual(report["2023"]["last_terminal"], "2022-01-01")
        self.assertEqual(report["2023"]["pairs"], 358)
        report["2023"]["coefficients"][0] = 42
        self.assertEqual(model.predict(ZERO), .002)
        self.assertEqual(model.report()["annual"]["2023"]["coefficients"][0], .002)

    def test_bad_rows_cannot_partially_advance_training(self):
        model = ExitLearning()
        model.begin(START)
        for item in (ZERO[:-1], list(ZERO), (3.01, *ZERO[1:]), (False, *ZERO[1:]), (inf, *ZERO[1:]),
                     (-3.1, *ZERO[1:]), (nan, *ZERO[1:])):
            with self.assertRaises(ValueError):
                model.predict(item)
            with self.assertRaises(ValueError):
                model.observe(START + DAY, [(ZERO, None), (item, .1)])
        for rows in (None, [(ZERO,)], [(ZERO, True)], [(ZERO, nan)], [(ZERO, inf)], [(ZERO, "1")]):
            with self.assertRaises(ValueError):
                model.observe(START + DAY, rows)
        model.observe(START + DAY, [(ZERO, -.01)])
        model.begin(date(2022, 1, 1))
        row = model.report()["annual"]["2022"]
        self.assertEqual((row["dates"], row["pairs"], row["withheld_dates"]), (1, 1, 0))

    def test_dates_are_monotone_and_a_signal_can_be_observed_only_once(self):
        model = ExitLearning()
        self.assertIsNone(model.prior)
        with self.assertRaises(ValueError):
            model.observe(START, [])
        with self.assertRaises(ValueError):
            model.begin(datetime(2021, 1, 1))
        with self.assertRaises(ValueError):
            model.predict(ZERO)
        model.begin(START)
        with self.assertRaises(ValueError):
            model.begin(START + DAY)
        with self.assertRaises(ValueError):
            model.observe(START, [])
        model.observe(START + 15 * DAY, [])
        with self.assertRaises(ValueError):
            model.observe(START + 16 * DAY, [])
        with self.assertRaises(ValueError):
            model.predict(ZERO)
        for invalid in (START, START - DAY):
            with self.assertRaises(ValueError):
                model.begin(invalid)
        model.begin(START + DAY)
        for invalid in (START + 14 * DAY, START + 15 * DAY, datetime(2021, 2, 1)):
            with self.assertRaises(ValueError):
                model.observe(invalid, [])
        model.observe(START + 16 * DAY, [])
