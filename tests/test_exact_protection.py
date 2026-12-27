"""ATR protection boundaries on synthetic decimal quotes."""

import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction
from math import inf, nextafter

from stock_pick_lab import research
from stock_pick_lab.data import Bar
from stock_pick_lab.economics import capture_choices, paper_plan


def history(selector="full", venue="XNAS", scale=1):
    bars = []
    highs = (12.53, 13.20) if selector == "full" else (12.57, 13.575)
    for i in range(253):
        day = date(2024, 1, 1) + timedelta(days=i)
        price = round(12.45 * (1 - max(238 - i, 0) * .001), 2)
        close = float(Fraction(str(price)) * scale)
        high = float(Fraction(str(highs[i % 2])) * scale)
        bars.append(Bar(day, venue, "007.A", close, high, close, close, 200000))
    return bars


class ProtectionTests(unittest.TestCase):
    def test_exact_ten_percent_stop_survives_the_independent_and_shared_cash_sizing_checks(self):
        bars = history()
        market = research.Market(bars, bars[-1].date, selector="full")
        row, = market.candidates(252)
        self.assertEqual(row["status"], "WATCH")
        self.assertEqual(row["stop"], 11.205)
        self.assertEqual(row["target"], 14.94)
        self.assertAlmostEqual(row["features"]["atr_14"], .415)
        independent, = capture_choices(market)["choices"]
        funded = paper_plan(market, row["ticker"])
        for plan in (independent, funded):
            self.assertEqual(plan["reason"], "conditional_open")
            self.assertGreater(plan["quantity"], 0)
            self.assertEqual(plan["stop"], row["stop"])

    def test_only_the_correct_side_of_a_one_step_shift_is_admitted(self):
        for selector in ("legacy", "full"):
            bars = history(selector)
            high = bars[-1].high
            for price, eligible in ((nextafter(high, 0), True), (high, True), (nextafter(high, inf), False)):
                with self.subTest(selector=selector, price=price):
                    bars[-1] = replace(bars[-1], high=price)
                    market = research.Market(bars, bars[-1].date, selector=selector)
                    row, = market.candidates(252)
                    self.assertEqual(row["status"] == "WATCH", eligible)
                    self.assertEqual("invalid_or_wide_stop" in row["reasons"], not eligible)
                    if not eligible:
                        self.assertIsNone(row["stop"])
                        self.assertIsNone(row["target"])

    def test_quote_units_and_host_arithmetic_cannot_change_the_boundary(self):
        for selector, multiple in (("legacy", 2), ("full", 3)):
            for venue, scale in (("XNAS", 1), ("XLON", 100), ("XTKS", 1000), ("NSE", Fraction(1, 100))):
                with self.subTest(selector=selector, venue=venue):
                    bars = history(selector, venue, scale)
                    expected = (Fraction("11.205") * scale, Fraction("14.94") * scale)
                    with localcontext(prec=4, rounding=ROUND_DOWN) as context:
                        context.clear_flags()
                        context.traps[Inexact] = True
                        self.assertEqual(research.protection_levels(bars, multiple), expected)
                        market = research.Market(bars, bars[-1].date, selector=selector)
                        row = market.analyze(bars[-1].key)
                        self.assertFalse(any(context.flags.values()))
                    self.assertEqual(row["status"], "WATCH")
                    self.assertEqual((row["stop"], row["target"]), tuple(map(float, expected)))

    def test_fourteen_ranges_include_the_preceding_close_and_exclude_older_extremes(self):
        bars = history()
        flat = [replace(b, open=100., high=100., low=100., close=100.) for b in bars]
        self.assertEqual(research.protection_levels(flat, 3), (100, 100))
        flat[-16] = replace(flat[-16], high=100000.)
        for prior in (98., 102.):
            flat[-15] = replace(flat[-15], high=200., low=1., close=prior)
            expected = (100 - Fraction(3, 7), 100 + Fraction(6, 7))
            for window in (flat, flat[-15:]):
                self.assertEqual(research.protection_levels(window, 3), expected)
        for window, multiple in ((flat[-14:], 2), (flat, 0), (flat, True), (flat, Decimal("2.5"))):
            with self.assertRaises(ValueError):
                research.protection_levels(window, multiple)
