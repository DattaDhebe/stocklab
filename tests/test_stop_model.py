"""Independent synthetic checks of two weighted, conditional offline fits."""

import json
import unittest
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from math import exp, fsum, isfinite
from unittest.mock import patch

from stock_pick_lab import stop_model
from stock_pick_lab.stop_model import fit_pair, predict_pair, support

ZERO = (0.0,) * 7
START = date(2019, 1, 2)


def cohort(*, dates=120, span=1095):
    rows = []
    for i in range(dates):
        day = START + timedelta(days=i * span // (dates - 1))
        # Type A has one profitable rise out of four, type B has two losing rises out of two.
        labels = [(True, True)] + [(False, False)] * 3 if i % 2 else [(True, False)] * 2
        rows.extend((day, ZERO, rose, win) for rose, win in labels)
    return rows


def varied():
    rows = []
    for i, (day, _, rose, win) in enumerate(cohort()):
        features = tuple(((i * 7 + j ** 2) % (j + 7) - 5) / 2 for j in range(6))
        stop = (3 * int(win) + i % 2) / 1.5
        rows.append((day, (*features, stop), rose, win))
    return rows


class StopModelTests(unittest.TestCase):
    def test_support_inclusive_limits_and_inconsistent_profit(self):
        rows = cohort()
        report = support(rows)
        self.assertEqual(report["counts"], {"no_rise": 180, "rise_no_win": 120, "rise_win": 60,
                                            "win_without_rise": 0})
        self.assertEqual((report["completed"], report["distinct_dates"], report["cohort_span_days"]),
                         (360, 120, 1095))
        self.assertEqual(report["blocked_by"], [])
        exactly = [row for i, row in enumerate(rows) if i % 6 != 5]
        self.assertEqual(len(exactly), 300)
        self.assertEqual(support(exactly)["blocked_by"], [])
        fit_pair(exactly)
        for values, reason in (
            (exactly[:-1], "insufficient_completed"), (cohort(dates=119), "insufficient_dates"),
            (cohort(span=1094), "insufficient_span"), ([], "insufficient_completed"),
            (rows + [(START, ZERO, False, True)], "win_without_rise"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(reason, support(values)["blocked_by"])
                with self.assertRaises(ValueError):
                    fit_pair(values)
        for label, reason in (((True, True), "missing_rise_win"), ((True, False), "missing_rise_no_win"),
                              ((False, False), "missing_no_rise")):
            missing = [r for r in rows if r[2:] != label]
            self.assertIn(reason, support(missing)["blocked_by"])
            with self.assertRaises(ValueError):
                fit_pair(missing)

    def test_second_stage_retains_the_all_completed_denominator(self):
        rows = cohort()
        for sample in (rows, rows + rows[:2] * 9):
            model = fit_pair(sample)
            result = predict_pair(model, ZERO)
            self.assertEqual(set(result), {"control", "with_stop"})
            for scores in result.values():
                self.assertEqual(set(scores), {"sale_rise_probability", "profit_probability"})
                # Equal mass per date gives (.25 + 1) / 2 and (.25 + 0) / 2.
                # Renormalizing the rises on each date would give .625 * .5.
                self.assertAlmostEqual(scores["sale_rise_probability"], .625, places=11)
                self.assertAlmostEqual(scores["profit_probability"], .125, places=11)

    def test_fixed_objective_stationary_in_every_coordinate(self):
        rows = varied()
        model = fit_pair(rows)
        counts = Counter(r[0] for r in rows)
        for name, width in (("control", 6), ("with_stop", 7)):
            arm = getattr(model, name)
            for conditional, beta in ((False, arm.sale), (True, arm.conditional)):
                self.assertEqual(len(beta), width + 1)
                errors = []
                for day, features, rose, win in rows:
                    if conditional and not rose:
                        continue
                    vector = (1., *features[:width])
                    linear = fsum(x * b for x, b in zip(vector, beta, strict=True))
                    p = 1 / (1 + exp(-linear))
                    errors.append((vector, (p - (win if conditional else rose)) / counts[day]))
                for j, slope in enumerate(beta):
                    penalty = 25 * slope if j else 0
                    gradient = fsum(x[j] * e for x, e in errors) + penalty
                    self.assertAlmostEqual(gradient, 0, delta=1e-8)

    def test_predictions_use_both_stages_and_only_one_arm_sees_the_stop(self):
        rows = varied()
        original = list(rows)
        model = fit_pair(rows)
        self.assertEqual(rows, original)
        self.assertEqual(model, fit_pair(tuple(rows[::-1])))
        low = predict_pair(model, ZERO)
        high = predict_pair(model, (*ZERO[:-1], 4))
        self.assertEqual(low["control"], high["control"])
        self.assertGreater(high["with_stop"]["profit_probability"], low["with_stop"]["profit_probability"])
        vector = (1, *rows[17][1])
        for name, scores in predict_pair(model, rows[17][1]).items():
            stage = getattr(model, name)
            first, second = (1 / (1 + exp(-fsum(x * b for x, b in zip(vector, beta))))
                             for beta in (stage.sale, stage.conditional))
            self.assertAlmostEqual(scores["sale_rise_probability"], first, places=13)
            self.assertAlmostEqual(scores["profit_probability"], first * second, places=13)

    def test_rare_outcomes_separable_collinear_features_and_extremes_stay_finite(self):
        rows = []
        for i, (day, _, _, _) in enumerate(cohort()):
            rose, win = i < 2, i == 0
            features = ((4 if rose else -4),) * 6 + (4 if win else 0,)
            rows.append((day, features, rose, win))
        model = fit_pair(rows)
        for features in (ZERO, (4,) * 7, (-4,) * 6 + (0,)):
            result = predict_pair(model, features)
            json.dumps(result, allow_nan=False)
            for pair in result.values():
                sale, profit = pair["sale_rise_probability"], pair["profit_probability"]
                self.assertTrue(isfinite(sale) and isfinite(profit))
                self.assertTrue(0 < profit <= sale < 1)

    def test_invalid_input_and_unavailable_models_never_score(self):
        rows = cohort()
        model = fit_pair(rows)
        invalid = (None, ZERO[:-1], ZERO + (0,), list(ZERO), (-4.01, *ZERO[1:]), (*ZERO[:-1], -.01),
                   (True, *ZERO[1:]), (*ZERO[:-1], "1"), (float("nan"), *ZERO[1:]),
                   (*ZERO[:-1], float("inf")), (10**1000, *ZERO[1:]), (*ZERO[:-1], 4.001))
        for features in invalid:
            with self.assertRaises(ValueError):
                predict_pair(model, features)
            with self.assertRaises(ValueError):
                fit_pair([*rows, (START, features, True, False)])
        for bad in ([rows[0]] * 200001, None, "rows", [None], [rows[0][:3]],
                    [(datetime(2020, 1, 1), ZERO, True, False)], [(START, ZERO, 1, False)],
                    [(START, ZERO, True, 0)]):
            with self.assertRaises(ValueError):
                support(bad)
        for bad in (None, {}, (), support(rows), model.control):
            with self.assertRaises(ValueError):
                predict_pair(bad, ZERO)

    def test_optimizer_failure_does_not_return_a_partial_model(self):
        with patch.object(stop_model, "_MAX_STEPS", 0), self.assertRaises(ValueError):
            fit_pair(varied())
        with self.assertRaises(TypeError):
            fit_pair(varied(), penalty=0)

    def test_incomplete_or_nonfinite_model_never_yields_one_usable_arm(self):
        model = fit_pair(cohort())
        for damaged in (None, replace(model.with_stop, sale=(0.,)),
                        replace(model.with_stop, conditional=(float("nan"),) * 8),
                        replace(model.with_stop, conditional=(1e308,) * 8)):
            with self.assertRaises(ValueError):
                predict_pair(replace(model, with_stop=damaged), (4.,) * 7)
