"""Synthetic settled sales, independent of any ranking or provider."""

import json
import math
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from unittest.mock import patch

from stock_pick_lab.charges import ChargeBill
from stock_pick_lab.economics import _Fill
from stock_pick_lab.profit_metrics import reconcile_sales, sales_report

REFERENCE = {"profit_prior": .4, "sale_rise_prior": .6}


def sale(offset, net, price, p, q, *, ticker="XNAS:A", issuer="ALPHA"):
    day = date(2024, 1, 2) + timedelta(days=offset)
    fill = _Fill(ticker, "completed", "time", day + timedelta(days=7), quantity=10,
                 entry=Decimal(100), exit=Decimal(price), profit=Decimal(net), outlay=Decimal(1000))
    scores = {"profit_probability": p, "sale_rise_probability": q}
    return day, issuer, fill, scores


class ProfitMetricsTests(unittest.TestCase):
    def test_reconciliation_groups_keep_each_funded_size_and_scored_population(self):
        omitted = sale(0, "-1", "50.1", .2, None)
        omitted[2].sale_above_entry = True  # Split-adjusted sale above entry.
        omitted[2].gross_pnl = Decimal(2)
        old = sale(7, "-0.25", "100.1", .5, .5)
        old[2].gross_pnl = Decimal(1)
        resized = sale(7, "0.75", "100.1", .5, .5)
        resized[2].quantity = 20
        resized[2].outlay = Decimal(2000)
        resized[2].gross_pnl = Decimal(2)
        added = sale(14, "0", "100.25", None, .2)
        with patch("stock_pick_lab.profit_metrics.log", side_effect=AssertionError("unexpected log loss")):
            result = reconcile_sales([omitted, old], [resized, added], REFERENCE)
        self.assertEqual(result["shared_changes"]["quantity"], 1)
        groups = result["groups"]
        self.assertEqual(set(groups), {"omitted", "shared_original", "shared_filtered", "added"})
        for name, gross, costs, net, nonwin in (
                ("omitted", 2, 3, -1, 1), ("shared_original", 1, 1.25, -.25, 1),
                ("shared_filtered", 2, 1.25, .75, 0), ("added", None, None, 0, 1)):
            group = groups[name]
            self.assertEqual((group["gross_after_slippage"], group["costs"], group["net"]), (gross, costs, net))
            self.assertEqual((group["completed"], group["wins"], group["losses"], group["breakeven"]),
                             (1, int(net > 0), int(net < 0), int(net == 0)))
            self.assertEqual(group["rises_without_net_gain"], nonwin)
        self.assertEqual(groups["omitted"]["profit"], {
            "scored": 1, "correct": 1, "positive_calls": 0, "correct_positive_calls": 0, "abstained": 0})
        self.assertEqual(groups["omitted"]["sale_rise"]["abstained"], 1)
        self.assertEqual(groups["shared_original"]["profit"]["correct_positive_calls"], 0)
        self.assertEqual(groups["shared_filtered"]["profit"]["correct_positive_calls"], 1)
        self.assertEqual(groups["shared_filtered"]["sale_rise"]["correct_positive_calls"], 1)
        self.assertEqual(groups["added"]["sale_rise"]["correct"], 0)
        self.assertEqual(groups["added"]["profit"]["abstained"], 1)
        json.dumps(result, allow_nan=False)

    def test_small_offsetting_sales_are_distinct_from_break_even_before_aggregation(self):
        rows = [sale(0, "1e-30", "100.01", .6, .6), sale(7, "-1e-30", "100.01", .6, None),
                sale(14, "0", "100.01", None, .5), sale(21, "0", "100", .1, 0)]
        with localcontext() as context:
            context.prec = 3
            report = sales_report(rows, REFERENCE)
            groups = reconcile_sales(rows, [], REFERENCE)["groups"]
        for result in (report, groups["omitted"]):
            self.assertEqual((result["wins"], result["losses"], result["breakeven"]), (1, 1, 2))
            self.assertEqual(result["net"], 0)
            self.assertEqual(result["rises_without_net_gain"], 2)
            self.assertEqual((result["profit"]["scored"], result["profit"]["correct"]), (3, 2))
            self.assertEqual(result["sale_rise"]["abstained"], 1)
        self.assertEqual(report["net_excluding_best_listing"], 0)
        self.assertEqual(sales_report(rows[:1], REFERENCE)["net_excluding_best_listing"], 0)
        self.assertEqual(groups["added"]["completed"], 0)
        self.assertEqual(groups["added"]["profit"]["scored"], 0)
        self.assertEqual(groups["shared_filtered"]["rises_without_net_gain"], 0)
        self.assertIsNone(groups["shared_original"]["costs"])

    def test_calibration_includes_extreme_probabilities_and_excludes_nulls_per_target(self):
        rows = [sale(0, "1", "99", 0, None),
                sale(0, "-1", "101", 1, .8, ticker="XNAS:B", issuer="BETA"),
                sale(7, "5", "100", .8, .4),
                sale(14, "3", "105", None, .9)]
        result = sales_report(rows, REFERENCE)
        p = result["profit"]
        self.assertEqual((p["scored"], p["scored_dates"]), (3, 2))
        self.assertAlmostEqual(p["log_loss"], -(2 * math.log(1e-15) + math.log(.8)) / 3)
        self.assertAlmostEqual(p["prior"]["log_loss"], -(2 * math.log(.4) + math.log(.6)) / 3)
        self.assertAlmostEqual(p["always_negative"]["log_loss"], -2 * math.log(1e-15) / 3)
        self.assertEqual([band["scored"] for band in p["bins"]], [1, 0, 0, 0, 2])
        self.assertEqual(p["bins"][-1]["mean_probability"], .9)
        self.assertEqual(p["bins"][-1]["observed"], .5)
        self.assertIsNone(p["bins"][2]["observed"])
        self.assertFalse(p["calibration_verified"])
        self.assertEqual(result["sale_rise"]["scored_dates"], 3)
        empty = sales_report([], REFERENCE)["profit"]
        self.assertIsNone(empty["log_loss"])
        self.assertIsNone(empty["prior"]["log_loss"])
        self.assertFalse(empty["calibration_verified"])
        json.dumps(result, allow_nan=False)

    def test_classification_and_all_completed_cash_have_different_denominators(self):
        rows = [
            sale(0, "20", "103", .8, None),
            sale(7, "-5", "100.25", .5, .4),
            sale(14, "0", "100", .25, .3, ticker="XNAS:B", issuer="BETA"),
            sale(21, "7", "102", None, .8, ticker="XNAS:B", issuer="BETA"),
        ]
        result = sales_report(rows, REFERENCE)
        self.assertEqual((result["completed"], result["wins"], result["sale_rises"]), (4, 2, 3))
        self.assertEqual((result["losses"], result["breakeven"]), (1, 1))
        self.assertEqual(result["win_rate"], .5)
        self.assertEqual(result["wilson_95_pct"], [15.0039, 84.9961])
        self.assertEqual((result["net"], result["expectancy"], result["profit_factor"]), (22, 5.5, 5.4))
        self.assertEqual((result["average_win"], result["average_loss"]), (13.5, -5))
        self.assertIsNone(result["gross_after_slippage"])
        self.assertIsNone(result["costs"])
        self.assertEqual(result["best_listing"]["ticker"], "XNAS:A")
        self.assertEqual(result["net_excluding_best_listing"], 7)
        profit, price = result["profit"], result["sale_rise"]
        self.assertEqual((profit["scored"], profit["abstained"], profit["correct"]), (3, 1, 2))
        self.assertEqual((profit["positive_calls"], profit["correct_positive_calls"]), (2, 1))
        self.assertEqual((profit["precision"], profit["recall"]), (.5, 1.))
        self.assertAlmostEqual(profit["brier"], (.2**2 + .5**2 + .25**2) / 3)
        self.assertEqual(profit["accuracy"], 2 / 3)
        self.assertEqual(profit["prior"]["accuracy"], 2 / 3)
        self.assertAlmostEqual(profit["prior"]["brier"], (.6**2 + 2 * .4**2) / 3)
        self.assertEqual(price["always_negative"]["accuracy"], 1 / 3)
        self.assertEqual(price["always_negative"]["brier"], 2 / 3)
        self.assertEqual((price["positive_calls"], price["correct_positive_calls"]), (1, 1))
        self.assertEqual((price["precision"], price["recall"]), (1, .5))
        self.assertEqual(price["prior"]["accuracy"], 2 / 3)
        self.assertFalse(result["verified_accuracy"])
        self.assertFalse(result["automatic_promotion"])
        json.dumps(result, allow_nan=False)

    def test_split_adjusted_rise_and_distribution_do_not_determine_net_labels(self):
        up = sale(0, "-1", "50.10", .3, .5)
        up[2].sale_above_entry = True
        up[2].gross_pnl = Decimal("2.00")
        down = sale(7, "1.50", "99.95", .9, .1)
        down[2].sale_above_entry = False
        down[2].gross_pnl = Decimal("2.25")
        result = sales_report([up, down], REFERENCE)
        self.assertEqual(result["profit"]["accuracy"], 1)
        self.assertEqual(result["sale_rise"]["accuracy"], 1)
        self.assertEqual((result["gross_after_slippage"], result["costs"], result["net"]), (4.25, 3.75, .5))

    def test_itemized_bill_fallback_never_extrapolates_to_unbilled_sales(self):
        row = sale(0, "9", "101", .7, .5)
        row[2].buy_charges = ChargeBill((("fee", Decimal(".3")),), Decimal(".3"))
        row[2].sell_charges = ChargeBill((("tax", Decimal(".7")),), Decimal(".7"))
        result = sales_report([row], REFERENCE)
        self.assertEqual((result["costs"], result["gross_after_slippage"]), (1, 10))
        self.assertIsNone(result["profit_factor"])
        mixed = sales_report([row, sale(7, "0", "100", None, None)], REFERENCE)
        self.assertIsNone(mixed["gross_after_slippage"])
        self.assertIsNone(mixed["costs"])

    def test_empty_abstained_and_all_non_calls_never_claim_precision(self):
        empty = sales_report([], REFERENCE)
        for key in ("win_rate", "wilson_95_pct", "average_loss", "average_win", "profit_factor",
                    "expectancy", "net_excluding_best_listing"):
            self.assertIsNone(empty[key])
        rows = [sale(0, "-10", "99", None, .1), sale(7, "5", "101", None, .3)]
        report = sales_report(rows, REFERENCE)
        self.assertEqual(report["win_rate"], .5)
        self.assertEqual(report["profit"]["abstained"], 2)
        for key in ("accuracy", "brier", "precision", "recall"):
            self.assertIsNone(report["profit"][key])
        self.assertIsNone(report["profit"]["prior"]["brier"])
        self.assertIsNone(report["sale_rise"]["precision"])
        self.assertEqual(report["sale_rise"]["recall"], 0)

    def test_bridge_matches_signal_listing_and_issuer_and_resizes_shared_sales(self):
        original = [sale(0, "-3", "101", .4, .8),
                    sale(0, "5", "102", .401, .6, ticker="XNAS:B", issuer="BETA"),
                    sale(14, "-2", "100", None, None)]
        filtered = [sale(0, "9", "102", .401, .6, ticker="XNAS:B", issuer="BETA"),
                    sale(21, "1", "101", .93, .7)]
        result = reconcile_sales(original, filtered, REFERENCE)
        self.assertEqual((result["original_net"], result["filtered_net"], result["net_effect"]), (0, 10, 10))
        for bucket, size, expected in (("omitted", 2, 5), ("shared", 1, 4), ("added", 1, 1)):
            self.assertEqual(result[bucket]["count"], size)
            self.assertEqual(result[bucket]["net_effect"], expected)
        for name, expected in (("above_prior", 5), ("other", -3), ("abstained", -2)):
            group = result["by_profit_prior"][name]
            self.assertEqual((group["completed"], group["net"]), (1, expected))
        self.assertEqual(result, reconcile_sales(original[::-1], filtered[::-1], REFERENCE))
        self.assertEqual(reconcile_sales([], [], REFERENCE)["net_effect"], 0)

    def test_decimal_bridge_precedes_conversion_even_with_low_host_precision(self):
        row = sale(0, "1000000000000000.03", "101", .5, .5)
        later = sale(0, "1000000000000000.05", "101", .5, .5)
        with localcontext() as context:
            context.prec = 4
            bridge = reconcile_sales([row], [later], REFERENCE)
            self.assertEqual(context.prec, 4)
        self.assertEqual(bridge["shared"]["net_effect"], .02)
        self.assertEqual(bridge["net_effect"], .02)

    def test_accuracy_bridge_separates_outcome_mix_from_classifier_changes(self):
        first = sale(0, "-10", "99", .4, None)
        win = sale(7, "10", "101", .45, .55)
        new = sale(7, "20", "102", .45, .55)
        new[2].quantity = 20
        new[2].day += timedelta(days=1)
        result = reconcile_sales([first, win], [new], REFERENCE)
        matched = result["shared_changes"]
        self.assertEqual((matched["quantity"], matched["entry"], matched["exit"], matched["day"]), (1, 0, 1, 1))
        shift = result["classification_change"]
        self.assertEqual(shift["profit"]["accuracy_change"], -.5)
        self.assertEqual(shift["profit"]["negative_share_change"], -.5)
        self.assertEqual(shift["profit"]["excess_accuracy_change"], 0)
        self.assertEqual(shift["sale_rise"]["accuracy_change"], 0)
        self.assertEqual((shift["sale_rise"]["original_scored"], shift["sale_rise"]["filtered_scored"]), (1, 1))
        loss = sale(7, "-5", "101", .45, .55)
        comparison = reconcile_sales([win], [loss], REFERENCE)
        self.assertEqual(comparison["shared_changes"]["win_status"], 1)
        self.assertEqual(comparison["classification_change"]["profit"]["negative_share_change"], 1)
        empty = reconcile_sales([win], [], REFERENCE)["classification_change"]["profit"]
        for key in ("accuracy_change", "negative_share_change", "excess_accuracy_change"):
            self.assertIsNone(empty[key])
        good, bad = sale(0, "1", "101", .6, .5), sale(7, "-2", "99", .7, .6)
        shift = reconcile_sales([good, bad], [good], REFERENCE)["classification_change"]["profit"]
        self.assertEqual(shift["accuracy_change"], .5)
        self.assertEqual(shift["negative_share_change"], -.5)
        self.assertEqual(shift["excess_accuracy_change"], 1)

    def test_false_completion_cannot_enter_classification_or_cash(self):
        for fields in ({"reason": "entry_capacity", "entry_blocker": "capacity"},
                       {"reason": "exit_capacity_or_limit", "exit_capacity": {"blocked_by": "volume"}}):
            signal, issuer, fill, scores = sale(0, "5", "101", .5, .5)
            row = signal, issuer, replace(fill, **fields), scores
            with self.assertRaises(ValueError):
                sales_report([row], REFERENCE)
            with self.assertRaises(ValueError):
                reconcile_sales([], [row], REFERENCE)

    def test_listing_reuse_does_not_merge_exposure_or_match_other_issuers(self):
        original = sale(0, "9", "101", 1, 1)
        replacement = sale(14, "-20", "98", 0, 0, issuer="BETA")
        report = sales_report([original, replacement], REFERENCE)
        self.assertEqual(report["best_listing"], {"ticker": "XNAS:A", "issuer": "ALPHA", "net": 9})
        self.assertEqual(report["net_excluding_best_listing"], -20)
        new_identity = sale(0, "3", "101", .7, .6, issuer="BETA")
        bridge = reconcile_sales([original], [new_identity], REFERENCE)
        self.assertEqual(bridge["shared"]["count"], 0)
        self.assertEqual(bridge["net_effect"], -6)
        with self.assertRaises(ValueError):
            reconcile_sales([original], [sale(7, "1", "101", 1, 1, ticker="XNYS:A")], REFERENCE)

    def test_refuse_partial_states_invalid_inputs_duplicates_and_changed_predictions(self):
        row = sale(0, "1", "102", .77, .67)
        day, issuer, fill, scores = row
        for change in ({"status": "unresolved"}, {"profit": None}, {"profit": Decimal("NaN")},
                       {"entry": Decimal(0)}, {"exit": Decimal(-1)}, {"profit": -1.0},
                       {"quantity": True}, {"day": day}, {"sale_above_entry": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                sales_report([(day, issuer, replace(fill, **change), scores)], REFERENCE)
        for p in (True, "0.1", float("inf"), float("nan"), 1.1, -.1):
            with self.assertRaises(ValueError):
                sales_report([sale(0, "1", "101", p, .5)], REFERENCE)
        with self.assertRaises(ValueError):
            sales_report([row, row], REFERENCE)
        with self.assertRaises(ValueError):
            sales_report([row], dict(REFERENCE, sale_rise_prior=None))
        with self.assertRaises(ValueError):
            reconcile_sales([row], [sale(0, "1", "102", .55, .67)], REFERENCE)
        fill.gross_pnl = Decimal(".8")
        with self.assertRaises(ValueError):
            sales_report([row], REFERENCE)
