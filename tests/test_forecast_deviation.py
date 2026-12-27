"""Fictional evidence for a diagnostic correction on the original stock forecast."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.deviation_metrics import Sample
from stock_pick_lab.horizon_recovery import Recovery
from tests.test_horizon_walk import FORECAST, SALE, VIEW
from tests.test_positive_feedback import LOSS, MISS, POSITIVE, REFUSAL

D = Decimal


def paired():
    control = {"gross": D(".03"), "sale_rise": D(".5"), "profit": D(".45"), "judgment": "below_prior"}
    return {"prior": control.copy(), "original": control.copy(), "refit": control.copy(),
            "deviation": dict(control, profit=D(".51"), sale_rise=D(".6"), judgment="kept")}


class MatchedTests(unittest.TestCase):
    def test_both_error_directions_net_costs_unknowns_and_negative_baseline(self):
        sample = Sample()
        empty = sample.report()
        self.assertIsNone(empty["deviation_minus_refit"]["profit"]["observed"])
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            sample.add(paired(), "completed", True, D("-3"), adjusted=True)
            sample.add(paired(), "completed", False, D("6"), adjusted=True)
            sample.add(paired(), "completed", False, D("0"), adjusted=True)
            sample.add(paired(), "unresolved")
            sample.add(paired(), "unfilled")
            sample.add(None, "completed", True, D("35"))
            result = sample.report()
        self.assertEqual(result["completed"], 3)
        self.assertEqual(result["completed_without_model"], 1)
        self.assertEqual(result["unresolved"], 1)
        self.assertEqual(result["unfilled"], 1)
        adjusted = result["models"]["deviation"]["profit"]
        self.assertEqual(adjusted["positive_calls"], 3)
        self.assertEqual(adjusted["recall"], 1)
        self.assertEqual(adjusted["specificity"], 0)
        self.assertEqual(adjusted["balanced_accuracy"], .5)
        self.assertAlmostEqual(adjusted["precision"], 1 / 3)
        self.assertAlmostEqual(adjusted["always_negative_accuracy_pct"], 200 / 3)
        self.assertEqual(adjusted["net_pnl"]["false_positive"], -3)
        prior = result["models"]["prior"]["profit"]
        self.assertEqual(prior["false_negative"], 1)
        self.assertEqual(prior["net_pnl"]["false_negative"], 6)
        self.assertIsNone(prior["precision"])
        self.assertEqual(sum(b["count"] for b in adjusted["calibration"]), 3)
        delta = result["deviation_minus_refit"]["profit"]
        self.assertAlmostEqual(delta["observed"], (.51**2 * 2 + .49**2 - .45**2 * 2 - .55**2) / 3)
        self.assertLess(delta["lower"], delta["observed"])
        self.assertGreater(delta["upper"], delta["observed"])
        json.dumps(result, allow_nan=False)

    def test_do_not_hide_undefined_rates_or_impossible_predictions(self):
        sample = Sample()
        models = paired()
        models["deviation"]["profit"] = D("1")
        sample.add(models, "completed", False, D("-2"))
        model = sample.report()["models"]["deviation"]["profit"]
        self.assertIsNone(model["balanced_accuracy"])
        self.assertIsNone(model["log_loss"])
        self.assertEqual(model["impossible_outcomes"], 1)
        with self.assertRaises(ValueError):
            sample.add(models, "unfilled", False, D("0"))
        with self.assertRaises(ValueError):
            sample.add(dict(models, deviation=dict(models["deviation"], gross=D("0"))), "completed", True, D("1"))


class DelayedTests(unittest.TestCase):
    def batch(self, study, day, sales, length=15):
        study.begin(day)
        rows = []
        for rank, (forecast, normal, doubled) in enumerate(sales, 1):
            row = {"ticker": "XTKS:00" + str(rank), "issuer": str(rank)}
            both = dict(VIEW, normal=normal, doubled=doubled, benchmark={"normal": None, "doubled": None})
            entry = {"rank": rank, "forecast": forecast, "original": both}
            original = study.walk.project(.53, .48, forecast)
            refit = study.project(rank, row, .53, .48, forecast, original)
            rows.append((row, entry, original, refit))
        for row, entry, original, refit in rows:
            study.observe(None, row, (day + timedelta(days=length),), None, None, None, entry, original, refit)

    def test_no_early_release_same_day_label_or_filtering_by_original_vote(self):
        study = Recovery(3, forecast_deviation=True, first_signal_year=2022)
        start = date(2022, 9, 1)
        for i in range(120):
            self.batch(study, start + timedelta(days=i),
                       [(FORECAST, SALE, LOSS), (POSITIVE, LOSS, REFUSAL), (POSITIVE, SALE, MISS)])
        last = start + timedelta(days=119 + 15)
        self.batch(study, last, [(POSITIVE, MISS, SALE)])
        before = study.deviation.report()["details"][-1]
        self.assertEqual(before["training_dates"], 119)
        self.assertEqual(before["status"], "insufficient_history")
        self.batch(study, last + timedelta(days=1), [(FORECAST, SALE, MISS), (POSITIVE, REFUSAL, LOSS)])
        after = study.deviation.report()
        a, b = after["details"][-2:]
        self.assertEqual(a["training_sales"], 360)
        self.assertEqual(a["training_dates"], 120)
        self.assertEqual(a["training_through"], str(last))
        self.assertEqual(a["status"], "adjusted")
        self.assertEqual(a["coefficients"], b["coefficients"])
        self.assertEqual(a["models"]["refit"]["gross"], a["models"]["deviation"]["gross"])
        for row in (a, b):
            for i, target in enumerate(("sale_rise", "profit"), 1):
                intercept, score, own = row["coefficients"][target]
                correction = intercept + score * row["features"][0] + own * row["features"][i]
                expected = max(0, min(1, row["models"]["original"][target] + correction))
                self.assertAlmostEqual(row["models"]["deviation"][target], expected, places=12)
        self.assertNotEqual(a["models"]["deviation"]["profit"], a["models"]["refit"]["profit"])
        self.assertEqual(a["confirmation"], "original_rejection")
        self.assertEqual(after["comparison"]["main"]["normal"]["all"]["completed"], 1)
        self.assertEqual(after["comparison"]["main"]["doubled"]["annual_positive"]["completed"], 2)
        self.assertFalse(after["automatic_promotion"])

    def test_first_year_and_dates_without_labels_stay_visible(self):
        study = Recovery(1, forecast_deviation=True, first_signal_year=2024)
        start = date(2024, 1, 1)
        for i in range(140):
            self.batch(study, start + timedelta(days=i), [(POSITIVE, SALE, SALE)] * 3)
        self.batch(study, date(2024, 12, 20), [(POSITIVE, MISS, SALE)])
        study.begin(date(2024, 12, 21))
        result = study.deviation.report()
        self.assertEqual(result["details"][0]["status"], "warmup_year")
        self.assertEqual(result["details"][0]["training_dates"], 140)
        self.assertIsNone(result["details"][0]["coefficients"])
        self.assertEqual(result["dates_without_completed_sale"], 2)
        self.assertEqual(result["comparison"]["main"]["normal"]["all"]["completed"], 0)

    def test_opt_in_compressed_demo_does_not_change_the_other_accounts(self):
        with TemporaryDirectory() as tmp:
            def cli(*args):
                return run(parser().parse_args(list(args)))
            demo = cli("demo", "--format", "horizon-replay", "--market", "uk",
                       "--compress", "--output", str(Path(tmp) / "demo"))
            args = ("replay-horizons", "--evidence", demo["evidence"], "--selector", "full",
                    "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"],
                    "--positive-feedback", "--funded-horizons", "--detail-limit", "0")
            original = cli(*args)
            changed = cli(*args, "--forecast-deviation")
            self.assertNotIn("deviation_review", original)
            self.assertNotEqual(changed["evidence_id"], original["evidence_id"])
            self.assertEqual(changed["reservation_set_id"], original["reservation_set_id"])
            self.assertEqual(changed["deviation_review"]["unknown"], 12)
            self.assertFalse(changed["deviation_review"]["verified_accuracy"])
            for name in ("swing", "positional"):
                self.assertEqual(changed[name]["positive_feedback"], original[name]["positive_feedback"])
                self.assertEqual(changed[name]["forecast_deviation"]["details"], [])
            for a, b in zip(original["funded"]["scenarios"], changed["funded"]["scenarios"], strict=True):
                for key in ("refit", "feedback", "funded_matches", "original", "confirmed"):
                    self.assertEqual(a[key], b[key])
                self.assertEqual(b["deviation"]["sales"], b["refit"]["sales"])
                self.assertIn("deviation_vs_refit", b)
                self.assertEqual(b["deviation_matches"]["refit"]["completed"], b["refit"]["sales"]["completed"])
            json.dumps(changed, allow_nan=False)
