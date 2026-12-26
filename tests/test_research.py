"""Point-in-time checks on deterministic synthetic listings."""

import math
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from statistics import mean, pstdev
from tempfile import TemporaryDirectory

from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import DEMO_MARKETS, write_demo
from stock_pick_lab.research import Market


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panels = {}
        with TemporaryDirectory() as folder:
            for name, benchmark in DEMO_MARKETS.items():
                path = Path(folder) / f"{name}.csv"
                venue = write_demo(path, name)["exchange"]
                cls.panels[venue] = (read_bars(path), benchmark)
        cls.bars, cls.benchmark = cls.panels["XNAS"]
        cls.alpha = [bar for bar in cls.bars if bar.key == "XNAS:ALPHA"]
        cls.end = cls.alpha[-1].date
        cls.market = Market(cls.bars, cls.end, cls.benchmark)

    def assert_withheld(self, row, reason):
        self.assertEqual(row["status"], "NO_TRADE")
        self.assertIn(reason, row["reasons"])
        for key in ("score", "stop", "target", "hypothetical_entry"):
            self.assertIsNone(row[key])

    def test_global_panel_requires_venue_and_matches_each_standalone_run(self):
        combined = [bar for bars, _ in self.panels.values() for bar in bars]
        with self.assertRaisesRegex(ValueError, "exchange"):
            Market(combined, self.end)
        for venue, (bars, benchmark) in self.panels.items():
            with self.subTest(exchange=venue):
                market = Market(combined, self.end, benchmark, venue.lower())
                self.assertEqual(market.screen(), Market(bars, self.end, benchmark).screen())
                self.assertEqual(market.context()["exchange"], venue)
                self.assertEqual(market.overview()["benchmark_sessions_matched"], len(self.alpha))
                self.assertTrue(all(key.startswith(venue + ":") for key in market.first))
        with self.assertRaises(ValueError):
            self.market.analyze("XLON:ALPHA")

    def test_future_prices_listings_and_venues_cannot_change_an_earlier_screen(self):
        cutoff = self.alpha[-40].date
        earlier = [bar for bar in self.bars if bar.date <= cutoff]
        future_listing = replace(self.alpha[-1], symbol="LATER")
        future_venue = replace(self.alpha[-1], exchange="NEW")
        full = self.bars + [future_listing]
        observed = Market(earlier, cutoff, self.benchmark)
        self.assertEqual(observed.screen(), Market(full + [future_venue], cutoff, self.benchmark).screen())
        i = len(observed.sessions) - 1
        self.assertEqual(observed.candidates(i), Market(full, self.end, self.benchmark).candidates(i))

    def test_cutoff_without_bars_blocks_current_candidates(self):
        stale = Market(self.bars, self.end + timedelta(days=1), self.benchmark)
        self.assertEqual(stale.context()["last_session"], self.end.isoformat())
        self.assertEqual(stale.screen()["watchlist"], [])
        self.assert_withheld(stale.analyze("XNAS:ALPHA"), "cutoff_missing")

    def test_missing_stock_sessions_and_short_history_reduce_coverage(self):
        for omitted, reason in ((-1, "missing_session"), (-88, "history_gap")):
            with self.subTest(omitted=omitted):
                bars = [b for b in self.bars if b != self.alpha[omitted]]
                market = Market(bars, self.end)
                self.assert_withheld(market.analyze("XNAS:ALPHA"), reason)
                self.assertEqual(market.overview()["missing_or_short"], 1)
                self.assertEqual(market.overview()["breadth_at_last_session"]["sma50"]["measured"], 7)
        short = Market(self.alpha[-199:], self.end)
        self.assert_withheld(short.analyze("XNAS:ALPHA"), "short_history")
        self.assertIsNone(short.overview()["breadth_at_last_session"]["sma200"]["pct"])
        self.assertEqual(Market(self.alpha[-200:], self.end).analyze("XNAS:ALPHA")["status"], "WATCH")

    def test_optional_benchmark_versus_requested_but_incomplete_benchmark(self):
        unbenchmarked = Market(self.bars, self.end).analyze("XNAS:ALPHA")
        self.assertEqual(unbenchmarked["status"], "WATCH")
        self.assertIsNone(unbenchmarked["features"]["relative_strength_63_pct"])
        gap = self.alpha[-20].date
        partial = [bar for bar in self.bars if bar.key != self.benchmark or bar.date != gap]
        for bars in (partial, self.alpha):
            market = Market(bars, self.end, self.benchmark)
            self.assertEqual(market.screen()["watch_count"], 0)
            self.assert_withheld(market.analyze("XNAS:ALPHA"), "benchmark_gap")

    def test_price_volume_volatility_relative_return_and_risk_math(self):
        row = self.market.analyze(" xnas:alpha ")
        self.assertEqual(row["status"], "WATCH")
        f = row["features"]
        prices = [b.close for b in self.alpha]
        idx = [b.close for b in self.bars if b.key == self.benchmark]
        ratio = prices[-1] / prices[-64]
        self.assertAlmostEqual(f["sma_50"], mean(prices[-50:]))
        self.assertAlmostEqual(f["sma_200"], mean(prices[-200:]))
        self.assertAlmostEqual(f["momentum_63_pct"], 100 * (ratio - 1))
        self.assertAlmostEqual(f["relative_strength_63_pct"], 100 * (ratio * idx[-64] / idx[-1] - 1))
        self.assertAlmostEqual(f["relative_volume"], self.alpha[-1].volume / mean(
            b.volume for b in self.alpha[-21:-1]
        ))
        changes = [math.log(prices[i]) - math.log(prices[i - 1]) for i in range(-20, 0)]
        self.assertAlmostEqual(f["log_volatility_20_pct"], 100 * pstdev(changes))
        ranges = []
        for i in range(-14, 0):
            high, low = self.alpha[i].high, self.alpha[i].low
            ranges.append(max(high - low, abs(high - prices[i - 1]), abs(low - prices[i - 1])))
        self.assertAlmostEqual(f["atr_14"], mean(ranges))
        self.assertAlmostEqual(row["stop"], prices[-1] - 2 * mean(ranges))
        self.assertAlmostEqual(row["target"], prices[-1] + 4 * mean(ranges))

    def test_quality_filters(self):
        thin = Market(self.bars, self.end, min_turnover=10_000_000)
        self.assert_withheld(thin.analyze("XNAS:SPL_THIN"), "below_turnover_floor")
        self.assert_withheld(self.market.analyze("XNAS:SPL_WILD"), "invalid_or_wide_stop")
        self.assert_withheld(self.market.analyze("XNAS:SPL_FALL"), "nonpositive_momentum")
        inactive = self.alpha.copy()
        inactive[-10] = replace(inactive[-10], volume=0)
        self.assert_withheld(Market(inactive, self.end).analyze("XNAS:ALPHA"), "inactive_session")
        flat = [replace(b, open=100, high=101, low=99, close=100) for b in self.alpha]
        self.assert_withheld(Market(flat, self.end).analyze("XNAS:ALPHA"), "unmeasurable_volatility")

    def test_limit_does_not_change_full_pool_counts_or_scores(self):
        complete = self.market.screen(50)
        top = self.market.screen(1)
        self.assertGreater(complete["watch_count"], 1)
        self.assertEqual(complete["watch_count"] + complete["excluded_count"], 8)
        self.assertEqual(complete["watch_count"], top["watch_count"])
        self.assertEqual(top["watchlist"], complete["watchlist"][:1])
        scores = [row["score"] for row in complete["watchlist"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_identical_candidates_share_midranks_and_break_ties_by_ticker(self):
        replica = [replace(b, symbol="TWIN") for b in self.alpha]
        rows = Market(replica + self.alpha, self.end).screen()["watchlist"]
        self.assertEqual([r["ticker"] for r in rows], ["XNAS:ALPHA", "XNAS:TWIN"])
        for row in rows:
            self.assertEqual(set(row["components"].values()), {50.0})
            self.assertEqual(row["score"], 50.0)

    def test_reject_invalid_arguments_and_duplicate_sessions(self):
        for limit in (False, 0, 51, 2.5):
            with self.assertRaises(ValueError):
                self.market.screen(limit)
        for floor in (-1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                Market(self.bars, self.end, min_turnover=floor)
        with self.assertRaises(ValueError):
            Market(self.alpha + [self.alpha[-1]], self.end)
        with self.assertRaises(ValueError):
            Market(self.bars, self.end, benchmark="XNAS:ALPHA")
        with self.assertRaises(ValueError):
            Market(self.bars, self.end, exchange="UNKNOWN")
        with self.assertRaises(ValueError):
            Market(self.bars, self.end, exchange="")
        with self.assertRaises(ValueError):
            Market(self.bars, self.end, benchmark=" ")
