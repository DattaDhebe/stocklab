"""Fictional close windows and released cohorts for the extra RSI slope."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_recovery import Recovery
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.rsi_momentum import RsiFit, feature
from tests.test_horizon_walk import FORECAST, SALE, VIEW


class MomentumTests(unittest.TestCase):
    def test_uses_fourteen_changes_and_five_sessions_between_endpoints(self):
        prices = [10, 9, 8, 7, 6] + list(range(5, 20))
        up = feature(prices)
        self.assertEqual(up["status"], "rising")
        self.assertEqual(up["current"], 100)
        self.assertAlmostEqual(up["earlier"], 100 * 9 / 14)
        self.assertAlmostEqual(up["change"], 5 / 7)
        self.assertEqual(up, feature([1000, 8] + prices))
        down = feature([50 - x for x in prices])
        self.assertEqual(down["status"], "fading")
        self.assertAlmostEqual(down["change"], -5 / 7)
        self.assertEqual(feature(list(range(1, 21)))["status"], "unchanged")
        self.assertEqual(feature([1, 2] * 10), {"current": 50, "earlier": 50, "change": 0, "status": "unchanged"})

    def test_distinguishes_missing_prices_from_flat_windows(self):
        self.assertEqual(feature([]), {"current": None, "earlier": None, "change": None, "status": "unavailable"})
        self.assertEqual(feature(list(range(1, 20))),
                         {"current": 100, "earlier": None, "change": None, "status": "unavailable"})
        for prices in ([2] * 20, [3] * 15 + [4] * 5, [4] * 5 + [3] * 15):
            flat = feature(prices)
            self.assertIsNone(flat["current"] if prices[-15] == prices[-1] else flat["earlier"])
            self.assertEqual(flat["status"], "flat")
            self.assertEqual(flat["change"], 0)
        for value in (0, -1, True, "2", None, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                feature([1] * 19 + [value])
        self.assertEqual(feature([1e308, 1e-308] * 10)["current"], 50)

    def test_one_weight_per_date_and_exact_release_for_both_fits(self):
        fit = RsiFit()
        walk = WalkForward(fit=fit)
        start = date(2021, 8, 20)
        with localcontext() as ctx:
            ctx.prec = 4
            ctx.traps[Inexact] = True
            for i in range(120):
                day = start + timedelta(days=i)
                walk.begin(day)
                count = 2 + i % 2
                projections = [walk.project(.50, .50, FORECAST) for _ in range(count)]
                for item in projections:
                    self.assertEqual(item.status, "warmup_year")
                    walk.record(item, day + timedelta(days=15), VIEW, extra_feature=Decimal(i % 2))
            walk.begin(date(2022, 1, 1))
            self.assertEqual(fit.dates, 119)
            with self.assertRaises(ValueError):
                fit.adjust(Decimal(0), Decimal(1))
            walk.begin(date(2022, 1, 2))
            self.assertEqual((fit.dates, fit.sales), (120, 300))
            projection = walk.project(.50, .50, FORECAST)
            self.assertEqual(projection.status, "adjusted")
            self.assertEqual(projection.models["score"]["profit"], Decimal(".7"))
            # 60 dates each with x=0,z=0 or z=1, always a positive label.
            # Solve [[240,60],[60,85]] against [120,60] * residual.
            delta = fit.adjust(Decimal(0), Decimal(1))
        for value, residual in zip(delta, (.03, .4, .6), strict=True):
            self.assertAlmostEqual(float(value), residual * (6600 + 7200) / 16800)
        json.dumps(walk.report(), allow_nan=False)

    def test_correlated_inputs_have_two_slopes_and_constant_zero_matches_control(self):
        fit, zero = RsiFit(), RsiFit()
        for _ in range(120):
            batch = [(Decimal(s), Decimal(0), Decimal(s), Decimal(-s), Decimal(s)) for s in (-1, 0, 1)]
            fit.add_batch(batch)
            zero.add_batch([(*row[:-1], Decimal(0)) for row in batch])
        x, z = Decimal(1), Decimal(1)
        _, sale, profit = fit.adjust(x, z)
        self.assertAlmostEqual(float(sale), 160 / 185)
        self.assertAlmostEqual(float(profit), -160 / 185)
        self.assertEqual(zero.adjust(x, z), zero.predict(x)["score"])
        for bad in (None, 0, Decimal("2.01"), Decimal("NaN")):
            with self.assertRaises(ValueError):
                fit.adjust(x, bad)

    def test_matched_costs_and_predeclared_signal_years_do_not_select_winners(self):
        recovery = Recovery(6, rsi_momentum=True)
        positive = feature([10, 9, 8, 7, 6] + list(range(5, 20)))
        negative = feature([10, 11, 12, 13, 14] + list(range(15, 0, -1)))
        forecast = dict(FORECAST, profit_probability=.51, profit_probability_exact="0.51",
                        sale_rise_probability=.51, sale_rise_probability_exact="0.51", judgment="kept")
        loss = dict(SALE, gross_return=-.06, net_return=-.07, net_pnl=-7, sale_rise=False, win=False)

        def batch(day, rows):
            recovery.begin(day)
            observations = []
            for rank, (indicator, sale, stress) in enumerate(rows, 1):
                row = {"ticker": "XNYS:T" + str(rank), "issuer": str(rank)}
                original = dict(VIEW, normal=sale, doubled=stress, benchmark={"normal": None, "doubled": None})
                entry = {"rank": rank, "forecast": forecast, "original": original}
                earlier = recovery.walk.project(.5, .5, forecast)
                refit = recovery.project(rank, row, .5, .5, forecast, earlier, indicator=indicator)
                observations.append((row, entry, earlier, refit))
            for row, entry, earlier, refit in observations:
                recovery.observe(None, row, (day + timedelta(days=15),), None, None, None, entry, earlier, refit)

        for i in range(150):
            batch(date(2021, 1, 1) + timedelta(days=i), [(positive, SALE, loss), (negative, loss, SALE)])
        batch(date(2022, 12, 30), [(negative, loss, SALE), (negative, {"status": "unresolved"}, loss)])
        batch(date(2023, 1, 2), [(positive, SALE, loss)])
        batch(date(2024, 12, 30), [(positive, loss, SALE)])
        batch(date(2025, 1, 2), [(negative, SALE, loss)])
        report = recovery.rsi.report()
        self.assertEqual(report["main_years"], [2022, 2023])
        self.assertEqual(report["follow_up_year"], 2024)
        self.assertEqual(report["released_sales"], 302)
        self.assertEqual(report["released_dates"], 152)
        self.assertEqual(report["details"][-3]["training_sales"], 300)
        sample = report["comparison"]["main"]["normal"]
        self.assertEqual(sample["completed"], 2)
        self.assertEqual(sample["adjusted"], 2)
        self.assertEqual(sample["unresolved"], 1)
        self.assertEqual(sample["confirmation_changes"]["removed"]["losses"], 1)
        self.assertEqual(sample["confirmation_changes"]["retained"]["wins"], 1)
        diff = sample["rsi_minus_refit"]
        self.assertTrue(diff["lower_profit_brier"])
        self.assertTrue(diff["no_higher_sale_rise_brier"])
        self.assertLess(diff["gross_mse_change_pp2"], 0)
        self.assertLess(diff["profit"]["observed"], 0)
        self.assertGreater(diff["profit"]["upper"], diff["profit"]["observed"])
        self.assertEqual(report["comparison"]["main"]["doubled"]["completed"], 3)
        self.assertEqual(report["comparison"]["by_signal_year"]["2023"]["normal"]["wins"], 1)
        follow = report["comparison"]["follow_up"]["normal"]
        self.assertEqual(follow["completed"], 1)
        self.assertFalse(follow["rsi_minus_refit"]["lower_profit_brier"])
        self.assertFalse(follow["rsi_minus_refit"]["no_higher_sale_rise_brier"])
        self.assertFalse(report["automatic_promotion"] or report["verified_forward"])
