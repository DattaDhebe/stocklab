"""Matched independent sales for four frozen prediction rules."""

import json
import unittest
from datetime import date
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from itertools import product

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
    def test_kept_calibration_uses_each_models_own_completed_after_cost_sales(self):
        audit = Comparison()
        loss = dict(forecasts(), original=prediction(rise=".85", profit=".8", kept=True),
                    offset=prediction(rise=".6", profit=".55", kept=True))
        win = dict(forecasts(), score=prediction(rise=".8", profit=".6", kept=True))
        flat = dict(forecasts(), original=prediction(rise=".7", profit=".6", kept=True),
                    score=prediction(rise=".95", profit=".9", kept=True))
        audit.add(loss, sale(.01, -.02, -2))   # Price rose but fees outweighed it.
        audit.add(win, sale(-.01, .03, 3))     # Income covered a price decline.
        audit.add(flat, sale(.02, 0, 0))       # A flat net outcome is a non-win.
        audit.add(forecasts(), sale(.01, .01, 1))
        for missing in (None, {"status": "skipped"}, {"status": "unfilled"}, {"status": "unresolved"}):
            audit.observe(flat, missing)
        report = audit.report()
        self.assertEqual(report["completed"], 4)
        expected = {"original": (2, 0, 70, 70, .5), "score": (2, 1, 75, 25, .485),
                    "offset": (1, 0, 55, 55, .3025), "prior": (0, 0, None, None, None)}
        for name, values in expected.items():
            kept = report["models"][name]["kept"]
            self.assertEqual((kept["count"], kept["wins"], kept["mean_profit_probability_pct"],
                              kept["calibration_gap_pp"], kept["profit_brier"]), values)
        economics = {"count", "wins", "losses", "breakeven", "net_win_rate_pct",
                     "mean_net_return_pct", "mean_net_pnl", "profit_factor"}
        for group in ("added", "removed", "shared", "none"):
            row = report["score_minus_original"][group]
            self.assertEqual(set(row), economics)
            self.assertEqual(row["count"], 1)

    def test_kept_gap_preserves_sign_when_both_displayed_rates_equal_fifty_percent(self):
        audit = Comparison()
        pair = dict(forecasts(), original=prediction(rise=".8", profit=".4" + "9" * 118, kept=True),
                    score=prediction(rise=".8", profit=".5" + "0" * 117 + "1", kept=True))
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            audit.add(pair, sale(.1, .02, 2))
            audit.add(pair, sale(.1, 0, 0))
            report = audit.report()
        for name, change in (("original", -1e-117), ("score", 1e-117)):
            kept = report["models"][name]["kept"]
            self.assertEqual(kept["net_win_rate_pct"], 50)
            self.assertEqual(kept["mean_profit_probability_pct"], 50)
            self.assertEqual(kept["calibration_gap_pp"], change)
            self.assertEqual(kept["profit_brier"], .25)

    def test_unresolved_bounds_match_joint_resolutions_including_no_grade(self):
        # Dropping a difficult case must be an explicit possibility in both
        # models at once. The extrema need not include every uncertain sale.
        for count in (0, 1):
            audit = Comparison()
            if count:
                audit.add(dict(forecasts(), score=prediction(profit=".7")), sale(.02, .01, 1))
            fixed = [Decimal("-.27")] * count
            for pending in ((), (".1",), (".1", ".9"), (".1", ".9", ".4")):
                if pending:
                    audit.observe(dict(forecasts(), score=prediction(profit=pending[-1])),
                                  {"status": "unresolved"})
                possible = []
                for assignment in product((None, 0, 1), repeat=len(pending)):
                    loss = fixed + [(Decimal(p) - y) ** 2 - (Decimal(".4") - y) ** 2
                                    for p, y in zip(pending, assignment, strict=True) if y is not None]
                    if loss:
                        possible.append(float(sum(loss) / len(loss)))
                result = audit.report()["score_minus_original"]
                self.assertEqual(result["paired"], count)
                self.assertEqual(result["profit_brier_change"], -.27 if count else None)
                self.assertEqual(result["profit_brier_bounds"], [min(possible), max(possible)] if possible else None)

    def test_date_bounds_allow_missing_sales_and_whole_optional_dates(self):
        # Each unknown can stay absent or supply one common label to the pair.
        # Check both endpoints against enumeration, including dates with no
        # sales, a partially observed date and several optional dates.
        unresolved = {"status": "unresolved"}
        pending = [(1, ".8"), (1, ".6"), (2, ".2"), (2, ".7"), (3, ".49")]
        for n in (0, 1):
            audit = Comparison()
            for status in (None, {"status": "skipped"}, {"status": "unfilled"}):
                audit.observe(forecasts(), status, signal=date(2025, 2, 4))
            fixed = []
            if n:
                pair = dict(forecasts(), original=prediction(profit=".5"), score=prediction(profit=".6"))
                audit.add(pair, sale(.02, .01, 1), signal=date(2025, 2, 1))
                fixed.append((1, ".6", 1))
            for size in range(len(pending) + 1):
                if size:
                    day, p = pending[size - 1]
                    pair = dict(forecasts(), original=prediction(profit=".5"), score=prediction(profit=p))
                    audit.observe(pair, unresolved, signal=date(2025, 2, day))
                possible = []
                for labels in product((None, 0, 1), repeat=size):
                    days = {}
                    extra = [(day, p, y) for (day, p), y in zip(pending[:size], labels, strict=True) if y is not None]
                    for day, p, y in fixed + extra:
                        difference = (Fraction(p) - y) ** 2 - (Fraction(".5") - y) ** 2
                        days.setdefault(day, []).append(difference)
                    if days:
                        possible.append(sum(sum(v) / len(v) for v in days.values()) / len(days))
                daily = audit.report()["by_date"]
                self.assertEqual(daily["scored_dates"], n)
                change = daily["score_minus_original"]
                self.assertEqual(change["profit_brier_change"], -.09 if n else None)
                expected = [float(min(possible)), float(max(possible))] if possible else None
                self.assertEqual(change["profit_brier_bounds"], expected)
                self.assertEqual(change["sale_rise_brier_bounds"], [0, 0] if possible else None)

    def test_date_endpoints_preserve_cancellation_before_rounding(self):
        audit = Comparison()
        base = prediction(profit=".5")
        high = prediction(rise=".8", profit=".8")
        close = prediction(rise=".4" + "9" * 118, profit=".5" + "0" * 117 + "1")
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            for day, prior, score in ((1, base, high), (2, high, close)):
                audit.add(dict(forecasts(), original=prior, score=score), sale(0, 0, 0), signal=date(2025, 2, day))
            audit.observe(forecasts(), {"status": "unresolved"}, signal=date(2025, 2, 3))
            change = audit.report()["by_date"]["score_minus_original"]
        diluted = float(Fraction("1e-119") / 3)
        self.assertEqual(change["profit_brier_bounds"], [diluted, 5e-120])
        self.assertEqual(change["sale_rise_brier_bounds"], [-5e-120, -diluted])
        self.assertEqual(change["profit_brier_change"], 5e-120)
        self.assertEqual(change["sale_rise_brier_change"], -5e-120)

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
        self.assertEqual(paired["sale_rise_brier_change"], -.105)
        self.assertEqual(paired["profit_brier_change"], -.195)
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
        self.assertEqual(change["paired"], 4)
        self.assertEqual(change["profit_brier_change"], 0)
        self.assertEqual(change["sale_rise_brier_change"], 0)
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
            for metric in ("net_win_rate_pct", "mean_net_return_pct", "mean_net_pnl", "profit_factor",
                           "mean_profit_probability_pct", "calibration_gap_pp", "profit_brier"):
                self.assertIsNone(model["kept"][metric])
        self.assertIsNone(report["score_minus_original"]["gross_mse_change_pp2"])
        self.assertEqual(report["score_minus_original"]["paired"], 0)
        self.assertIsNone(report["score_minus_original"]["profit_brier_change"])
        self.assertIsNone(report["score_minus_original"]["sale_rise_brier_change"])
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

    def test_signed_brier_changes_survive_equal_displayed_losses(self):
        audit = Comparison()
        # Each model displays 0.25 for both scores, even though the exact
        # predictions lie on opposite sides of one half by 10**-119.
        lower = ".4" + "9" * 118
        higher = ".5" + "0" * 117 + "1"
        pair = dict(forecasts(), original=prediction(profit=".5"), score=prediction(rise=lower, profit=higher))
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            audit.add(pair, sale(0, 0, 0))
            report = audit.report()
        for target in ("sale_rise", "profit"):
            for name in ("score", "original"):
                self.assertEqual(report["models"][name][target]["brier"], .25)
        paired = report["score_minus_original"]
        self.assertEqual(paired["paired"], 1)
        self.assertEqual(paired["sale_rise_brier_change"], -1e-119)
        self.assertEqual(paired["profit_brier_change"], 1e-119)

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
