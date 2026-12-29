"""Shared capital across a short signal schedule and its longer swing-only extension."""

import json
import unittest
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, _Pair
from tests.test_evidence import fixture
from tests.test_funded_cutoff import run_books
from tests.test_horizon_funding import market, offer


def release(view, indexes, before, **kwargs):
    return run_books(view, indexes, before, lengths={"swing": 15, "positional": 90},
                     **kwargs)["release_review"]


class WindowExtensionTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=350)
        self.view = market(self.data)
        self.days = self.view.sessions
        self.before = self.days[344]

    def test_same_terminal_mark_and_distinct_sales_from_later_signals_only(self):
        # The first common purchase sells during the added signal span. The
        # proposal at 260 is still blocked by that holding. Day 329 crosses the cutoff.
        result = release(self.view, (252, 253, 260, 268, 328, 329), self.before)
        report = result["window_extension"]
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["status"], "compared")
        self.assertEqual((report["common_dates"], report["swing_dates"], report["extra_dates"]), (2, 5, 3))
        self.assertEqual(report["first_signal"], str(self.days[252]))
        self.assertEqual(report["last_common_signal"], str(self.days[253]))
        self.assertEqual(report["last_swing_signal"], str(self.days[328]))
        self.assertEqual(report["through"], result["through"])
        self.assertEqual(report["observed_through"], str(self.days[343]))
        swing = [row for row in result["scenarios"] if row["horizon"] == "swing"]
        self.assertEqual(len(report["scenarios"]), 2)
        for row, expected in zip(report["scenarios"], swing, strict=True):
            self.assertTrue(row["complete"])
            self.assertEqual(row["matched_closes"], 2)
            self.assertEqual(row["costs"], expected["costs"])
            self.assertEqual(row["benchmark_return_pct"], expected["benchmark_return_pct"])
            self.assertEqual((row["distinct_extra_sales"], row["shared_extra_sales"]), (2, 2))
            for name in ("original", "confirmed"):
                side = row[name]
                self.assertEqual((side["extra_offers"], side["extra_reserved"], side["extra_sales"]), (3, 2, 2))
                self.assertEqual(side["common"]["completed"], 1)
                self.assertEqual(side["extended"]["completed"], 3)
                self.assertEqual(side["extended"]["ledger_id"], expected[name]["ledger_id"])
                self.assertEqual(side["extended"]["max_drawdown_pct"], expected[name]["max_drawdown_pct"])
                self.assertEqual(Fraction(side["net_change"]),
                                 Fraction(side["extended"]["net"]) - Fraction(side["common"]["net"]))

    def test_missing_comparisons_have_separate_reasons(self):
        for end, status, common, swing in ((266, "no_swing_windows", 0, 0), (268, "no_common_dates", 0, 1),
                                            (344, "no_extension", 2, 2)):
            with self.subTest(end=end):
                review = release(self.view, (252, 253), self.days[end])["window_extension"]
                self.assertEqual((review["status"], review["common_dates"], review["swing_dates"]),
                                 (status, common, swing))
                self.assertEqual(review["scenarios"], [])
                self.assertEqual(review["through"], str(self.days[end - 1]))

    def test_grid_and_extra_order_audits_preserve_the_same_prefix(self):
        args = self.view, (252, 253, 268), self.before
        plain = release(*args, options=FundingOptions(grid=True))
        expanded = release(*args, options=FundingOptions(grid=True), order_review=True,
                           opening_cap=True, market_filter=True)
        self.assertEqual(len(plain["window_extension"]["scenarios"]), 12)
        self.assertEqual(expanded["window_extension"], plain["window_extension"])

    def test_local_costs_and_recurring_stop_prices_reconcile_before_display_rounding(self):
        for profile in (("XLON", "Europe/London", "GBP"), ("XTKS", "Asia/Tokyo", "JPY"),
                        ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(market=profile[0]):
                data = fixture(*profile, count=350)
                data["bars"][2 * 270]["low"] = 29
                review = release(market(data), (252, 268, 328), self.before)["window_extension"]
                for row in review["scenarios"]:
                    side = row["original"]
                    exact = Fraction(side["extended"]["net"]) - Fraction(side["common"]["net"])
                    self.assertEqual(Fraction(side["net_change"]), exact)
                    self.assertNotEqual(exact, Fraction(str(float(exact))))
                    self.assertGreater(side["max_drawdown_change_pp"], 0)

    def test_idle_and_asymmetric_accounts_are_not_pooled(self):
        def revised(view, i):
            return dict(offer(view, i), score="below_prior", original="kept" if i == 328 else "abstained")

        with patch("tests.test_funded_cutoff.offer", revised):
            report = release(self.view, (252, 328), self.before)["window_extension"]
        for row in report["scenarios"]:
            self.assertEqual((row["distinct_extra_sales"], row["shared_extra_sales"]), (1, 0))
            self.assertEqual(row["original"]["extra_sales"], 1)
            idle = row["confirmed"]
            self.assertTrue(idle["complete"])
            self.assertEqual((idle["extra_offers"], idle["extra_sales"], idle["net_change"]), (1, 0, "0"))
            self.assertEqual(idle["max_drawdown_change_pp"], 0)

    def test_missing_extension_does_not_erase_a_complete_control(self):
        review = release(self.view, (252, 268), self.before, missing=(268,))["window_extension"]
        for row in review["scenarios"]:
            self.assertFalse(row["complete"])
            self.assertIsNone(row["distinct_extra_sales"])
            side = row["original"]
            self.assertTrue(side["common"]["complete"])
            self.assertEqual(side["extended"]["halt"]["reason"], "missing_reservation")
            self.assertIsNone(side["extended"]["net"])
            self.assertIsNone(side["net_change"])
            self.assertIsNone(side["extra_offers"])
            self.assertIsNone(side["extra_sales"])
            self.assertIsNone(side["max_drawdown_change_pp"])

    def test_an_earlier_available_close_cannot_settle_either_run(self):
        view = market(self.data, 260)
        review = release(view, (252, 254), self.before)["window_extension"]
        self.assertEqual(review["observed_through"], str(self.days[260]))
        for row in review["scenarios"]:
            self.assertFalse(row["complete"])
            self.assertIsNone(row["benchmark_return_pct"])
            self.assertIsNone(row["confirmed"]["common"]["net"])
            self.assertIsNone(row["confirmed"]["net_change"])

    def test_a_gap_after_the_sales_withholds_the_entire_period_benchmark(self):
        del self.data["bars"][2 * 300 + 1]
        report = release(market(self.data), (252, 268), self.before)["window_extension"]
        for row in report["scenarios"]:
            self.assertTrue(row["complete"])
            self.assertIsNone(row["benchmark_return_pct"])
            self.assertIsNotNone(row["original"]["net_change"])
            for side in ("common", "extended"):
                self.assertIsNone(row["original"][side]["excess_vs_benchmark_pp"])

    def test_changed_prefix_ledger_or_cash_prevents_comparison(self):
        from stock_pick_lab.window_extension import WindowExtension

        def pair(indexes):
            return _Pair(self.days, "released", indexes, "swing", 15, "normal",
                         _terms(self.view, None, 100000), Decimal(100000), ("rank", "standard", "none"),
                         {}, 0, ("original", "confirmed"), None, 2025, through=343)

        with self.assertRaisesRegex(ValueError, "prefix"):
            WindowExtension([pair((252, 253, 254))], [pair((252, 254))], (252, 254))
        for change in ("ledger", "debit", "benchmark"):
            full, common = pair((252, 254)), pair((252,))
            audit = WindowExtension([full], [common], (252,))
            view = self.view.at(252).market()
            for case in (full, common):
                case.step(252, view, {252: []}, self.days[253:268], set(), {})
            if change == "ledger":
                common.books["original"]._digest.update(b"altered")
            elif change == "debit":
                common.books["confirmed"].cash = Decimal("99999.9999999999999999999999999999999")
            else:
                full.index_gap = True
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "prefix|benchmark"):
                audit.observe(252)
