"""Only original, released sales may influence a later research estimate."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_walk import WalkForward

FORECAST = {"profit_probability": .4, "profit_probability_exact": "0.4", "profit_prior": .45,
            "sale_rise_probability": .6, "sale_rise_probability_exact": "0.6", "sale_rise_prior": .5,
            "expected_gross": .04, "gross_prior": 0, "judgment": "below_prior"}
SALE = {"status": "completed", "reason": "time", "day": "2022-01-02", "sale_rise": True, "win": True,
        "gross_return": .07, "net_return": .06, "net_pnl": 6.0}
VIEW = {"coverage": {"complete": True}, "normal": SALE, "doubled": SALE}


class HorizonWalkTests(unittest.TestCase):
    def test_separate_early_sales_keep_the_full_release_clock_and_date_weight(self):
        expanded = WalkForward()
        day = date(2022, 1, 1)
        end = day + timedelta(days=15)
        expanded.begin(day)
        projection = expanded.project(.55, .55, FORECAST)
        omitted = dict(VIEW, coverage={"complete": False})
        prefix = {"first_gap": "2022-01-03", "normal": SALE, "doubled": {"status": "unresolved"}}
        for invalid in (dict(prefix, first_gap="2022-01-02"), dict(prefix, first_gap="2022-01-17")):
            with self.assertRaises(ValueError):
                expanded.record(projection, end, omitted, pre_gap=invalid)
        with self.assertRaises(ValueError):
            expanded.record(projection, end, VIEW, pre_gap=prefix)
        expanded.record(projection, end, VIEW)
        expanded.record(projection, end, omitted, pre_gap=prefix)
        expanded.record(projection, end, omitted, pre_gap=dict(prefix, normal={"status": "unresolved"}, doubled=SALE))
        expanded.begin(end)
        self.assertEqual(expanded.fit.sales, 0)
        expanded.begin(end + timedelta(days=1))
        self.assertEqual((expanded.fit.sales, expanded.fit.dates), (2, 1))

    def record(self, walk, day, results, days=15):
        walk.begin(day)
        estimates = [walk.project(.55, .55, FORECAST) for _ in results]
        for estimate, view in zip(estimates, results):
            walk.record(estimate, day + timedelta(days=days), view)
        return [estimate.report() for estimate in estimates]

    def test_strict_group_release_ignores_ineligible_or_revised_sales(self):
        walk = WalkForward()
        start = date(2022, 1, 1)
        for i, status in enumerate(("unfilled", "unresolved", "skipped")):
            self.record(walk, start + timedelta(days=i),
                        [VIEW, dict(VIEW, coverage={"complete": False}), dict(VIEW, normal={"status": status})])
        walk.begin(start + timedelta(days=15))
        self.assertEqual(walk.report()["released_sales"], 0)
        walk.begin(start + timedelta(days=16))
        self.assertEqual(walk.report()["released_sales"], 1)
        walk.begin(start + timedelta(days=18))
        self.assertEqual(walk.report()["released_sales"], 3)
        self.assertEqual(walk.report()["released_dates"], 3)
        with self.assertRaises(ValueError):
            walk.begin(start)

    def test_original_errors_not_corrected_errors_and_year_warmup(self):
        walk = WalkForward()
        start = date(2022, 1, 1)
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            for i in range(120):
                self.record(walk, start + timedelta(days=i), [VIEW] * (2 + i % 2))
            warm, = self.record(walk, date(2022, 12, 17), [VIEW])
            self.assertEqual(warm["status"], "warmup_year")
            self.assertEqual(warm["training_sales"], 300)
            self.assertEqual(warm["models"]["score"], warm["models"]["original"])
            # On Jan 1 the Dec 17 cohort is due and must still be withheld.
            first, second = self.record(walk, date(2023, 1, 1), [VIEW, VIEW])
            self.assertEqual(first, second)
            self.assertEqual(first["training_dates"], 120)
            self.assertEqual(first["training_sales"], 300)
            self.assertEqual(first["status"], "adjusted")
            self.assertEqual(first["models"]["score"]["judgment"], "kept")
            self.assertAlmostEqual(first["models"]["score"]["gross"], .055)
            self.assertEqual(first["models"]["score"]["profit"], .7)
            later, = self.record(walk, date(2023, 1, 17), [VIEW])
        self.assertAlmostEqual(later["models"]["score"]["profit"], .4 + .6 * 122 / 242)
        self.assertEqual(later["training_dates"], 122)
        self.assertEqual(later["training_sales"], 303)
        result = walk.report()
        self.assertFalse(result["automatic_promotion"])
        self.assertEqual(result["normal"]["completed"], 3)
        self.assertEqual(result["doubled"]["completed"], 3)
        self.assertEqual(result["by_signal_year"]["2023"]["normal"], result["normal"])
        self.assertLess(result["normal"]["score_minus_original"]["gross_mse_change_pp2"], 0)
        self.assertEqual(result["normal"]["score_minus_original"]["added"]["count"], 3)
        json.dumps(result, allow_nan=False)

    def test_evaluation_uses_each_cost_sample_but_training_uses_ordinary_sales(self):
        walk = WalkForward()
        for i in range(120):
            self.record(walk, date(2021, 1, 1) + timedelta(days=i), [VIEW] * 3)
        self.record(walk, date(2022, 1, 1),
                    [dict(VIEW, normal={"status": "unresolved"}), dict(VIEW, doubled={"status": "unfilled"})])
        walk.begin(date(2022, 1, 17))
        self.assertEqual(walk.report()["released_sales"], 361)
        self.assertEqual(walk.report()["normal"]["completed"], 1)
        self.assertEqual(walk.report()["doubled"]["completed"], 1)

    def test_abstentions_and_incomplete_paths_never_create_labels(self):
        walk = WalkForward()
        day = date(2022, 1, 1)
        walk.begin(day)
        abstention = walk.project(.6, .5, {"judgment": "abstained"})
        walk.record(abstention, day + timedelta(days=90), VIEW)
        self.assertIsNone(abstention.report()["models"])
        walk.begin(date(2023, 1, 1))
        self.assertEqual(walk.report()["released_dates"], 0)
        prediction = walk.project(.6, .5, FORECAST)
        self.assertEqual(prediction.report()["status"], "insufficient_history")
        with self.assertRaises(ValueError):
            walk.record(prediction, day, VIEW)
        self.assertEqual(walk.report()["released_sales"], 0)
        self.assertIsNone(walk.report()["normal"]["score_minus_original"]["gross_mse_change_pp2"])
        self.assertEqual(Decimal(str(prediction.report()["models"]["score"]["profit"])), Decimal("0.4"))
