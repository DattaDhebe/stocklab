"""Exact class thresholds, matched error bounds and settled-account attribution."""

import unittest
from copy import deepcopy
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from itertools import product
from math import log
from statistics import fmean
from types import SimpleNamespace

from stock_pick_lab.deviation_metrics import Sample, check_vote, funded_sales
from tests.test_horizon_account_metrics import sale

D = Decimal


def models(refit=".6", deviation=".5"):
    def row(rise, profit, judgment):
        return {"gross": D(".02"), "sale_rise": D(rise), "profit": D(profit), "judgment": judgment}

    return {
        "prior": row(".5", ".36", "at_prior"),
        "original": row(".8", ".7", "kept"),
        "refit": row("1", refit, "kept" if D(refit) > D(".36") else "below_prior"),
        "deviation": row("1", deviation, "kept" if D(deviation) > D(".36") else "below_prior"),
    }


def settled(net="3"):
    return dict(sale(0, net, ticker="XTKS:001", issuer="DELTA"), rank=1, exit_quantity=10)


def offer():
    return {"ticker": "XTKS:001", "issuer": "DELTA", "rank": 1,
            "original": "kept", "refit": "kept", "deviation": "kept",
            "deviation_adjusted": True, "deviation_models": models()}


def review(row, refit, deviation):
    offers = {("2025-02-03", "XTKS:001", "DELTA"): row}
    return funded_sales(offers, {"refit": SimpleNamespace(sales=refit),
                                 "deviation": SimpleNamespace(sales=deviation)})


class DeviationMetricsTests(unittest.TestCase):
    def test_decimal_call_and_error_comparison_precede_display_rounding(self):
        just_below = ".4" + "9" * 70
        self.assertEqual(float(just_below), .5)
        sample = Sample()
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            sample.add(models(just_below, ".5"), "completed", True, D("1e-120"), adjusted=True)
            report = sample.report()
        refit = report["models"]["refit"]["profit"]
        revised = report["models"]["deviation"]["profit"]
        self.assertEqual(refit["false_negative"], 1)
        self.assertEqual(revised["true_positive"], 1)
        self.assertEqual(revised["net_pnl"]["true_positive"], 1e-120)
        self.assertEqual(refit["brier"], revised["brier"])
        delta = report["deviation_minus_refit"]
        self.assertLess(delta["profit"]["observed"], 0)
        self.assertTrue(delta["lower_profit_brier"])
        self.assertTrue(delta["no_higher_sale_rise_brier"])
        self.assertIsNone(revised["balanced_accuracy"])

    def test_bin_boundaries_use_exact_probabilities_and_include_one(self):
        sample = Sample()
        rates = ["0", ".199999999999999999999", ".2", ".399999999999999999999",
                 ".4", ".599999999999999999999", ".6", ".799999999999999999999", ".8", "1"]
        likelihoods = []
        for i, rate in enumerate(rates):
            win = bool(i % 2)
            likelihoods.append(float(rate) if win else 1 - float(rate))
            sample.add(models(deviation=rate), "completed", True, D(1 if win else 0), adjusted=True)
        result = sample.report()["models"]["deviation"]["profit"]
        self.assertEqual(result["impossible_outcomes"], 0)
        self.assertAlmostEqual(result["log_loss"], -fmean(map(log, likelihoods)))
        self.assertEqual(result["always_negative_accuracy_pct"], 50)
        self.assertEqual(result["always_negative_brier"], .5)
        self.assertEqual(result["accuracy_pct"], 60)
        self.assertEqual(result["balanced_accuracy"], .6)
        self.assertEqual(result["net_pnl"]["false_positive"], 0)
        self.assertEqual(len(result["calibration"]), 5)
        for i, band in enumerate(result["calibration"]):
            self.assertEqual((band["lower"], band["upper"]), (i / 5, (i + 1) / 5))
            self.assertEqual((band["count"], band["observed_rate"]), (2, .5))
            self.assertAlmostEqual(band["mean_probability"], (2 * i + 1) / 10)

    def test_unknown_bounds_match_all_optional_negative_and_positive_grade_combinations(self):
        pairs = [(".2", ".7"), (".9", ".75"), (".45", ".45")]

        def delta(pair, outcome):
            old, new = map(Fraction, pair)
            return (new - outcome) ** 2 - (old - outcome) ** 2

        for completed in (False, True):
            with self.subTest(completed=completed):
                sample = Sample()
                settled_errors = []
                if completed:
                    sample.add(models(), "completed", True, D("1"), adjusted=True)
                    settled_errors.append(delta((".6", ".5"), 1))
                for pair in pairs:
                    sample.add(models(*pair), "unresolved", adjusted=True)
                for status in ("unfilled", "skipped"):
                    sample.add(models("0", "1"), status, adjusted=True)
                sample.add(None, "unresolved")
                possibilities = []
                for outcomes in product((None, 0, 1), repeat=len(pairs)):
                    errors = settled_errors + [delta(pair, y) for pair, y in zip(pairs, outcomes, strict=True)
                                               if y is not None]
                    if errors:
                        possibilities.append(sum(errors) / len(errors))
                result = sample.report()
                self.assertEqual(result["unresolved"], 3)
                self.assertEqual(result["adjusted"], int(completed))
                changes = result["deviation_minus_refit"]
                bounds = changes["profit"]
                self.assertEqual(bounds["lower"], float(min(possibilities)))
                self.assertEqual(bounds["upper"], float(max(possibilities)))
                self.assertEqual(bounds["observed"], float(settled_errors[0]) if completed else None)
                self.assertIs(changes["lower_profit_brier"], False if completed else None)

    def test_rejected_input_cannot_partially_record_an_observation(self):
        sample = Sample()
        sample.add(models(), "completed", False, D("-1"))
        before = sample.report()
        for name, value in (("sale_rise", D("-1e-100")), ("profit", D("1.00000000000000001")),
                            ("profit", D("NaN")), ("gross", D("Infinity")), ("profit", .5)):
            broken = models()
            broken["refit"][name] = value
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                sample.add(broken, "completed", True, D("3"), adjusted=True)
        for rose, pnl in ((1, D("1")), (True, D("NaN")), (False, 0), (None, None)):
            with self.subTest(rose=rose, pnl=pnl), self.assertRaises(ValueError):
                sample.add(models(), "completed", rose, pnl)
        self.assertEqual(sample.report(), before)


class FundedDeviationTests(unittest.TestCase):
    def test_accounts_grade_their_own_sales_even_when_rise_and_profit_differ(self):
        row = offer()
        original = deepcopy(row)
        results = review(row, [settled()], [settled("-.25")])
        self.assertEqual(row, original)
        for name in ("refit", "deviation"):
            self.assertEqual(results[name]["completed"], 1)
            for method, model in results[name]["models"].items():
                self.assertEqual(model["sale_rise"]["true_positive"], 1)
                if method == "prior":
                    cell = "false_negative" if name == "refit" else "true_negative"
                else:
                    cell = "true_positive" if name == "refit" else "false_positive"
                self.assertEqual(model["profit"][cell], 1)
        row.update(refit="below_prior", deviation_models=models(".25", ".5"))
        asymmetric = review(row, [], [settled()])
        self.assertEqual(asymmetric["refit"]["completed"], 0)
        self.assertEqual(asymmetric["deviation"]["completed"], 1)
        with self.assertRaises(ValueError):
            review(row, [settled()], [])

    def test_one_sale_per_original_offer_per_account_with_matching_dates_issuer_and_rank(self):
        valid = settled()
        for changed in ([valid, dict(valid)], [dict(valid, issuer="OTHER")],
                        [dict(valid, ticker="XTKS:1")], [dict(valid, signal_date="2025-02-02")],
                        [dict(valid, rank=2)], [dict(valid, rank=True)], [dict(valid, status="unresolved")]):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                review(offer(), [], changed)

    def test_stored_offer_must_itself_match_the_sale_and_the_confirmed_models(self):
        for changes in ({"ticker": "XTKS:OTHER"}, {"issuer": "OTHER"}, {"rank": 3},
                        {"deviation_models": None, "deviation_adjusted": False},
                        {"deviation_models": models(".25")}, {"original": "below_prior"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                review(dict(offer(), **changes), [settled()], [])

    def test_abstention_and_adjusted_flags_are_explicit_even_without_sales(self):
        abstain = dict(offer(), original="abstained", refit="abstained", deviation="abstained",
                       deviation_models=None, deviation_adjusted=False)
        check_vote(abstain)
        for changes in ({"deviation_adjusted": True}, {"deviation_adjusted": 0}, {"refit": "kept"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check_vote(dict(abstain, **changes))

    def test_unadjusted_fallback_must_match_exact_probabilities_even_when_votes_agree(self):
        row = dict(offer(), deviation_adjusted=False, deviation_models=models(".5", ".5"))
        check_vote(row)
        self.assertEqual(review(row, [settled()], [])["refit"]["adjusted"], 0)
        row["deviation_models"]["deviation"]["profit"] = D(".499999999999999999999")
        self.assertEqual(float(row["deviation_models"]["deviation"]["profit"]), .5)
        with self.assertRaises(ValueError):
            check_vote(row)
        with self.assertRaises(ValueError):
            review(row, [settled()], [])
