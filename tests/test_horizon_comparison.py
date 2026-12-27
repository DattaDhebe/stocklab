"""Matched independent sales for four frozen prediction rules."""

import json
import unittest
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_comparison import Comparison


def prediction(gross="0", rise=".5", profit=".4", kept=False):
    return {"gross": Decimal(gross), "sale_rise": Decimal(rise), "profit": Decimal(profit),
            "judgment": "kept" if kept else "below_prior"}


def forecasts(original=False, score=False):
    return {"prior": prediction(), "original": prediction(kept=original),
            "offset": prediction(".01"), "score": prediction(kept=score)}


def sale(gross, net, cash):
    return {"status": "completed", "reason": "time", "gross_return": gross, "net_return": net, "net_pnl": cash,
            "sale_rise": gross > 0, "win": cash > 0}


class HorizonComparisonTests(unittest.TestCase):
    def test_matched_probabilities_signed_bias_and_gross_loss_units(self):
        audit = Comparison()
        first = dict(forecasts(), original=prediction(".01"), score=prediction(".03", ".8", ".2", True))
        second = dict(forecasts(), original=prediction(".04"), score=prediction("-.01", ".5", ".7", True))
        audit.add(first, sale(.05, -.01, -10))   # Higher sale, negative net.
        audit.add(second, sale(-.02, .01, 15))   # A distribution funds a profit.
        report = audit.report()
        self.assertEqual(report["completed"], 2)
        self.assertEqual(set(report["models"]), {"prior", "original", "offset", "score"})
        for result in report["models"].values():
            self.assertEqual(result["profit"]["scored"], 2)
            self.assertEqual(result["sale_rise"]["scored"], 2)
        score = report["models"]["score"]
        self.assertEqual(score["gross_mse_pp2"], 2.5)
        self.assertEqual(score["gross_bias_pp"], -.5)
        self.assertEqual(score["sale_rise"]["brier"], .145)
        self.assertEqual(score["sale_rise"]["accuracy_pct"], 50)
        self.assertEqual(score["profit"]["brier"], .065)
        self.assertEqual(score["profit"]["correct"], 2)
        self.assertEqual(score["profit"]["accuracy_pct"], 100)
        original = report["models"]["original"]
        self.assertEqual((original["gross_mse_pp2"], original["gross_bias_pp"]), (26, 1))
        paired = report["score_minus_original"]
        self.assertEqual(paired["paired"], 2)
        self.assertEqual(paired["gross_mse_change_pp2"], -23.5)
        kept = score["kept"]
        self.assertEqual((kept["count"], kept["wins"], kept["net_win_rate_pct"]), (2, 1, 50))
        self.assertEqual((kept["mean_net_return_pct"], kept["mean_net_pnl"], kept["profit_factor"]), (0, 2.5, 1.5))
        json.dumps(report, allow_nan=False)

    def test_selection_changes_keep_their_own_denominators_and_local_amounts(self):
        audit = Comparison()
        for old, new, net, pnl in ((False, True, .01, 7), (True, False, -.2, -100),
                                   (True, True, 0, 0), (False, False, .2, 12)):
            audit.add(forecasts(old, new), sale(.02, net, pnl))
        report = audit.report()
        change = report["score_minus_original"]
        for name, net, cash in (("added", 1, 7), ("removed", -20, -100), ("shared", 0, 0), ("none", 20, 12)):
            cell = change[name]
            self.assertEqual((cell["count"], cell["mean_net_return_pct"], cell["mean_net_pnl"]), (1, net, cash))
        self.assertEqual(change["shared"]["breakeven"], 1)
        self.assertIsNone(change["shared"]["profit_factor"])
        self.assertEqual(change["removed"]["profit_factor"], 0)
        self.assertEqual(change["none"]["wins"], 1)
        for name, cash in (("original", -50), ("score", 3.5)):
            kept = report["models"][name]["kept"]
            self.assertEqual((kept["count"], kept["mean_net_pnl"]), (2, cash))
        self.assertIsNone(report["models"]["prior"]["kept"]["mean_net_return_pct"])

    def test_zero_denominators_are_unavailable(self):
        report = Comparison().report()
        self.assertEqual(report["completed"], 0)
        for model in report["models"].values():
            self.assertIsNone(model["gross_mse_pp2"])
            self.assertIsNone(model["gross_bias_pp"])
            for target in ("sale_rise", "profit"):
                self.assertEqual(model[target]["correct"], 0)
                self.assertIsNone(model[target]["accuracy_pct"])
                self.assertIsNone(model[target]["brier"])
            for metric in ("net_win_rate_pct", "mean_net_return_pct", "mean_net_pnl", "profit_factor"):
                self.assertIsNone(model["kept"][metric])
        self.assertIsNone(report["score_minus_original"]["gross_mse_change_pp2"])
        self.assertEqual(report["score_minus_original"]["none"]["count"], 0)
        json.dumps(report, allow_nan=False)

    def test_decimal_half_threshold_and_paired_difference_precede_display_rounding(self):
        audit = Comparison()
        inputs = forecasts()
        inputs["original"] = prediction(".1")
        inputs["score"] = prediction(".1" + "0" * 98 + "1", ".499999999999999999999", ".50")
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            audit.add(inputs, sale(0, 0, 0))
            result = audit.report()
        models = result["models"]
        self.assertEqual(models["score"]["sale_rise"]["correct"], 1)
        self.assertEqual(models["score"]["profit"]["correct"], 0)
        self.assertEqual(models["score"]["gross_mse_pp2"], models["original"]["gross_mse_pp2"])
        self.assertEqual(result["score_minus_original"]["gross_mse_change_pp2"], 2e-97)

    def test_incomplete_or_invalid_pairs_are_rejected_without_partial_updates(self):
        audit = Comparison()
        good = sale(.02, .01, 1)
        audit.add(forecasts(), good)
        original = audit.report()
        for bad in (None, {}, {"status": "unresolved"}, dict(good, win=1), dict(good, sale_rise=False),
                    dict(good, net_pnl=0), dict(good, net_return=-.01), dict(good, gross_return=float("inf")),
                    dict(good, net_return=float("nan")), dict(good, net_pnl=True)):
            with self.subTest(sale=bad), self.assertRaises(ValueError):
                audit.add(forecasts(), bad)
        for bad in (None, {}, dict(forecasts(), extra=prediction()), dict(forecasts(), prior=None),
                    {k: v for k, v in forecasts().items() if k != "offset"}):
            with self.assertRaises(ValueError):
                audit.add(bad, good)
        for key, bad in (("gross", Decimal("NaN")), ("profit", None), ("sale_rise", Decimal("Infinity")),
                         ("profit", Decimal("1.01")), ("sale_rise", Decimal("-.1")),
                         ("gross", .03), ("profit", True), ("judgment", "")):
            inputs = forecasts()
            inputs["score"][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.add(inputs, good)
        self.assertEqual(audit.report(), original)

    def test_later_mutation_and_reporting_do_not_change_observations(self):
        forecasts_today = forecasts(score=True)
        observation = sale(.02, .01, 7)
        audit = Comparison()
        audit.add(forecasts_today, observation)
        first = audit.report()
        forecasts_today["score"]["judgment"] = "removed"
        observation.update(net_return=-.001, net_pnl=-1, win=False)
        self.assertEqual(first, audit.report())
        first["models"]["score"]["kept"]["wins"] = 0
        audit.add(forecasts_today, observation)
        last = audit.report()
        self.assertEqual(last["completed"], 2)
        self.assertEqual(last["models"]["score"]["kept"]["wins"], 1)
        self.assertEqual(last["models"]["score"]["kept"]["mean_net_pnl"], 7)
