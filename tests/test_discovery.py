"""Exchange-neutral discovery, chronology and diagnostic coverage."""
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.data import Bar, collect
from stock_pick_lab.demo import DEMO_MARKETS, write_demo
from stock_pick_lab.replay import backtest
from stock_pick_lab.research import Market


def rising(count=260, symbol="0005.A", venue="XHKG", rate=0.1):
    for i in range(count):
        close = 100 + rate * i
        yield Bar(date(2024, 1, 1) + timedelta(days=i), venue, symbol,
                  close, close + 1, close - 1, close, 100)


class DiscoveryTests(unittest.TestCase):
    def test_warmup_is_per_listing_and_recovers_exactly_after_the_last_gap(self):
        for venue in ("XTKS", "XLON", "XNAS", "NSE"):
            bars = list(rising(265, venue=venue))
            ticker = bars[0].key
            broken = bars[:11] + bars[12:]
            combined = broken + list(rising(12, "OTHER", venue))
            before = Market(combined, bars[-2].date, selector="full")
            with self.subTest(venue=venue):
                self.assertFalse(before.health()["history_sufficient"])
                history = before.explain(ticker)["history"]
                self.assertEqual(history["last_break"], bars[11].date.isoformat())
                self.assertEqual(history["usable_tail"], 252)
                self.assertEqual(history["shortfall"], 1)
                market = Market(combined, bars[-1].date, selector="full")
                self.assertEqual(market.health()["complete_histories"], 1)
                analysis = market.explain(ticker)
                self.assertEqual(analysis["history"]["usable_tail"], 253)
                self.assertEqual(analysis["history"]["shortfall"], 0)
                self.assertEqual(analysis["status"], "WATCH")
                self.assertAlmostEqual(analysis["features"]["sma_200"],
                                       sum(b.close for b in bars[-200:]) / 200)

    def test_components_with_equal_rank_sums_stay_tied(self):
        from stock_pick_lab.research import _rank
        fields = ("trend_strength", "risk_adjusted_trend", "relative_volume")
        triples = [(5, 0, 0), (0, 1, 4), (1, 2, 1), (2, 3, 2),
                   (3, 4, 3), (4, 5, 5), (6, 6, 6)]
        rows = [{"features": dict(zip(fields, t, strict=True)), "components": {}} for t in triples]
        _rank(rows, "full")
        self.assertEqual(rows[0]["score"], rows[1]["score"])

    def market(self, count=260):
        a = list(rising(count))
        bars = a + list(rising(count, "B")) + list(rising(count, "C", rate=0.2))
        return Market(bars + list(rising(count, "PASSIVE", "INDEX")),
                      a[-1].date, "INDEX:PASSIVE", selector="full")

    def test_full_history_and_rank_before_truncation(self):
        self.assertEqual(self.market(252).screen()["watch_count"], 0)
        market = self.market(253)
        result = market.screen(1)
        self.assertEqual(result["watch_count"], 3)
        self.assertEqual(result["watchlist"], market.screen(3)["watchlist"][:1])
        self.assertEqual(result["watchlist"][0]["ticker"], "XHKG:C")
        a, b = market.screen()["watchlist"][1:]
        self.assertEqual(a["ticker"], "XHKG:0005.A")
        self.assertEqual(a["score"], b["score"])
        self.assertAlmostEqual(a["stop"], a["close"] - 6)
        self.assertEqual(a["features"]["rsi_14"], 100)
        self.assertTrue(a["features"]["daily_rules"]["positional_momentum"]["entry"])
        self.assertEqual(a["components"]["relative_volume"], 50)
        self.assertEqual(backtest(market)["windows"], 0)
        self.assertEqual(backtest(self.market())["first_signal"], "2024-09-09")

    def test_inactive_or_low_volume_and_no_unknown_selector(self):
        bars = list(rising())
        bars[-1] = replace(bars[-1], volume=99)
        stock = Market(bars, bars[-1].date, selector="full")
        self.assertIn("below_average_volume", stock.analyze(bars[-1].key)["reasons"])
        with self.assertRaises(ValueError):
            Market(bars, bars[-1].date, selector="partial")

    def test_full_history_requires_activity_before_the_volume_window(self):
        bars = list(rising())
        bars[-245] = replace(bars[-245], volume=0)
        self.assertIn("inactive_session", self.market_one(bars).analyze(bars[-1].key)["reasons"])
        self.assertEqual(Market(bars, bars[-1].date).screen()["watch_count"], 1)

    def test_breadth_bounds_and_unavailable_index(self):
        market = self.market()
        report = market.overview()["regime"]
        self.assertEqual(report["sma200_bounds_pct"], [100, 100])
        self.assertEqual(report["diagnostic"], "unchanged")
        self.assertFalse(report["applied"])
        stock = list(rising())
        m = Market(stock + list(rising(20, "SHORT")), stock[-1].date)
        result = m.overview()["regime"]
        self.assertEqual(result["sma200_bounds_pct"], [50, 100])
        self.assertEqual(result["diagnostic"], "unavailable")
        self.assertIsNone(result["reference_multiplier"])

    def test_ids_and_selection_invariant_to_future(self):
        bars = list(rising())
        earlier = Market(bars[:253], bars[252].date, selector="full")
        full = Market(bars[::-1], bars[252].date, selector="full")
        self.assertEqual(earlier.screen(), full.screen())
        self.assertEqual(len(full.context()["input_id"]), 64)
        self.assertEqual(earlier.candidates(252), self.market_one(bars).candidates(252))

    @staticmethod
    def market_one(bars):
        return Market(bars, bars[-1].date, selector="full")

    def test_repeat_import_is_idempotent_conflict_refused(self):
        with TemporaryDirectory() as directory:
            for name in DEMO_MARKETS:
                source = Path(directory) / f"{name}.csv"
                dest = source.with_suffix(".out.csv")
                write_demo(source, name)
                first = collect([source], dest, reuse=True)
                self.assertEqual(first["added"], first["rows"])
                previous = dest.stat().st_mtime_ns
                again = collect([source], dest, reuse=True)
                self.assertEqual(again["added"], 0)
                self.assertEqual(again["duplicates"], first["rows"])
                self.assertEqual(previous, dest.stat().st_mtime_ns)
                with self.assertRaises(ValueError):
                    collect([source], dest, reuse=True, ticker="XTKS:DIFFERENT")
