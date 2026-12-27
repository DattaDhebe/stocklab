"""Strict moving-average comparisons on fictional exchange prices."""

import unittest
from datetime import date, timedelta
from decimal import ROUND_DOWN, Inexact, localcontext
from math import nextafter

from stock_pick_lab import research
from stock_pick_lab.data import Bar


def _bars(closes, venue):
    start = date(2024, 1, 1)
    for i, price in enumerate(closes):
        day = start + timedelta(days=i // 5 * 7 + i % 5)
        yield Bar(day, venue, "0003", price, price + .001, price - .001, price, 300000)


def _market(closes, *, venue="XNAS", selector="full", benchmark=None):
    bars = list(_bars(closes, venue))
    cutoff = bars[-1].date
    if benchmark:
        bars.extend(_bars(benchmark, "INDEX"))
    return research.Market(bars, cutoff, "INDEX:0003" if benchmark else None, selector=selector)


def _tie(millis, n=50, earlier=1.20):
    # Equal and opposite decimal moves within each trailing mean.
    price = millis / 1000
    return [earlier] * (253 - n) + [price] * (n - 3) + [(millis - 1) / 1000, (millis + 1) / 1000, price]


class TrendTieTests(unittest.TestCase):
    def test_close_equal_to_fast_average_is_not_a_breakout_or_exit(self):
        for venue in ("XNAS", "XLON", "XTKS", "NSE"):
            for selector in ("legacy", "full"):
                for ticks in (1282, 1289):
                    with self.subTest(venue=venue, selector=selector, ticks=ticks):
                        market = _market(_tie(ticks), venue=venue, selector=selector)
                        row = market.analyze(venue + ":0003")
                        self.assertEqual(row["status"], "NO_TRADE")
                        self.assertIn("trend_filter", row["reasons"])
                        self.assertEqual(market.overview()["breadth_at_last_session"]["sma50"]["above"], 0)
                        if selector == "full":
                            self.assertEqual(row["features"]["daily_rules"]["trend"],
                                             {"entry": False, "exit": False})

    def test_close_next_to_fast_average_is_not_rounded_to_a_tie(self):
        for rising in (True, False):
            price = 1.289 if rising else 1.282
            values = _tie(1289 if rising else 1282, earlier=1.20 if rising else 1.35)
            for direction in (-1, 0, 1):
                # Moving one earlier quote by a single float step changes the
                # exact average, even when its displayed value cannot change.
                values[-4] = nextafter(price, price - direction)
                row = _market(values).analyze("XNAS:0003")
                f = row["features"]
                expected = int(rising and direction > 0) - int(not rising and direction < 0)
                with self.subTest(rising=rising, direction=direction):
                    self.assertEqual(research.trend_relation(price, f), expected)
                    self.assertEqual(row["status"] == "WATCH", expected == 1)
                    self.assertEqual(f["daily_rules"]["trend"]["exit"], direction < 0 or not rising)

    def test_fast_equals_slow_even_with_different_constituents(self):
        for earlier, recent in (([1.003, 1.001], [1.0, 1.004]), ([1.004, 1.0], [1.001, 1.003])):
            values = [1.0] * 53 + earlier * 75 + recent * 25
            for direction in (0, -1, 1):
                values[-200] = nextafter(earlier[0], earlier[0] - direction)
                for selector in ("legacy", "full"):
                    row = _market(values, selector=selector).analyze("XNAS:0003")
                    with self.subTest(earlier=earlier, direction=direction, selector=selector):
                        self.assertEqual("trend_filter" in row["reasons"], direction <= 0)
                        if selector == "full":
                            self.assertEqual(row["features"]["daily_rules"]["trend"],
                                             {"entry": direction > 0, "exit": direction < 0})
                falling = values[:-50] + recent[::-1] * 25
                row = _market(falling).analyze("XNAS:0003")
                self.assertEqual(research.trend_relation(row["close"], row["features"]),
                                 -1 if direction < 0 else 0)

    def test_breadth_and_benchmark_use_the_same_strict_boundary(self):
        rising = [1 + i / 1000 for i in range(253)]
        tied = _tie(1282, n=200)
        result = _market(tied, benchmark=rising).overview()
        self.assertEqual(result["breadth_at_last_session"]["sma200"]["above"], 0)
        self.assertEqual(result["regime"]["sma200_bounds_pct"], [0, 0])
        self.assertEqual(result["regime"]["diagnostic"], "reduced")
        self.assertEqual(_market(rising, benchmark=tied).overview()["regime"]["diagnostic"], "cash")
        neighbor = _tie(1289, n=200)
        neighbor[-4] = nextafter(1.289, 0)
        self.assertEqual(_market(rising, benchmark=neighbor).overview()["regime"]["diagnostic"], "unchanged")

    def test_strict_positional_and_inclusive_reversion_exits(self):
        for ticks in (1282, 1289):
            values = _tie(ticks, n=200)
            values[-127:-125] = values[-3:-1]
            rules = _market(values).analyze("XNAS:0003")["features"]["daily_rules"]
            self.assertEqual(rules["positional_momentum"], {"entry": False, "exit": False})
        values = _tie(1630, n=20)
        for direction in (-1, 0, 1):
            values[-4] = nextafter(1.63, 1.63 - direction)
            rules = _market(values).analyze("XNAS:0003")["features"]["daily_rules"]
            self.assertEqual(rules["mean_reversion"]["exit"], direction >= 0)
            self.assertEqual(rules["swing_breakout"]["exit"], direction < 0)

    def test_reversion_band_is_strict_at_two_population_deviations(self):
        values = [1.5] * 233 + [1.63] * 16 + [1.62] * 4
        for direction in (0, -1, 1):
            values[-1] = nextafter(1.62, 1.62 + direction)
            rules = _market(values).analyze("XNAS:0003")["features"]["daily_rules"]
            self.assertEqual(rules["mean_reversion"]["entry"], direction < 0)

    def test_local_decimal_context_and_ordinary_record_shape(self):
        prices = _tie(1282, n=200)
        expected = _market(prices).analyze("XNAS:0003")
        with localcontext(prec=6, rounding=ROUND_DOWN) as context:
            context.clear_flags()
            context.traps[Inexact] = True
            self.assertEqual(_market(prices).analyze("XNAS:0003"), expected)
            self.assertFalse(any(context.flags.values()))
        self.assertEqual(expected["features"]["sma_relations"]["close_vs_sma_200"], 0)
        for selector in ("legacy", "full"):
            market = _market([1 + i / 1000 for i in range(253)], selector=selector)
            self.assertNotIn("sma_relations", market.analyze("XNAS:0003")["features"])
