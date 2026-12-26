import json
import unittest
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from statistics import fmean, stdev
from tempfile import TemporaryDirectory

from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import DEMO_MARKETS, is_demo, write_demo


class DemoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name) / "demo.csv"
        self.stats = write_demo(self.output)

    def test_reproducible_and_no_overwrite(self):
        other = self.output.with_name("other.csv")
        write_demo(other)
        self.assertEqual(self.output.read_bytes(), other.read_bytes())
        self.output.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            write_demo(self.output)
        self.assertEqual(self.output.read_bytes(), b"keep me")

    def test_complete_panel_and_detection(self):
        bars = read_bars(self.output)
        self.assertEqual(len(bars), 4050)
        self.assertTrue(is_demo(bars))
        self.assertTrue(is_demo([b for b in bars if b.exchange == "INDEX"]))
        self.assertTrue(is_demo([b for b in bars if b.symbol == "ALPHA"]))
        real_names = [replace(b, date=date(2020, 1, 1)) for b in bars if b.symbol in {"ALPHA", "NIFTY50"}]
        self.assertFalse(is_demo(real_names))
        self.assertTrue(is_demo([b for b in bars if b.symbol == "SPL_WAVE"]))
        json.dumps(self.stats)
        self.assertTrue(self.stats["synthetic"])
        self.assertEqual(self.stats["rows"], len(bars))
        dates = defaultdict(set)
        for b in bars:
            self.assertLess(b.date.weekday(), 5)
            dates[b.key].add(b.date)
        self.assertEqual(len(dates), 9)
        self.assertEqual(len(dates["INDEX:NIFTY50"]), 450)
        self.assertEqual(max(dates["INDEX:NIFTY50"]), date(2025, 12, 31))
        self.assertTrue(all(sessions == dates["INDEX:NIFTY50"] for sessions in dates.values()))

    def test_each_market_has_its_own_benchmark_exchange_and_prices(self):
        venues = {"india": "NSE", "us": "XNAS", "uk": "XLON", "japan": "XTKS"}
        self.assertEqual(set(venues), set(DEMO_MARKETS))
        starts = set()
        for market, exchange in venues.items():
            with self.subTest(market=market):
                output = self.output.with_name(f"{market}.csv")
                stats = write_demo(output, market=market)
                bars = read_bars(output)
                self.assertTrue(is_demo(bars))
                self.assertEqual(stats["market"], market)
                self.assertEqual(stats["exchange"], exchange)
                self.assertEqual(stats["benchmark"], DEMO_MARKETS[market])
                self.assertEqual({b.exchange for b in bars}, {exchange, "INDEX"})
                self.assertEqual({b.key for b in bars if b.exchange == "INDEX"}, {stats["benchmark"]})
                alpha = [b for b in bars if b.key == f"{exchange}:ALPHA"]
                self.assertEqual(len(alpha), 450)
                starts.add(alpha[0].open)
                if market == "india":
                    self.assertEqual(self.output.read_bytes(), output.read_bytes())
        self.assertEqual(len(starts), len(venues))

    def test_invalid_market_before_creating_a_file(self):
        other = self.output.with_name("bad.csv")
        with self.assertRaises(ValueError):
            write_demo(other, market="unknown")
        self.assertFalse(other.exists())

    def test_data_exercises_different_scenarios(self):
        series = defaultdict(list)
        for bar in read_bars(self.output):
            series[bar.key].append(bar)
        alpha = series["NSE:ALPHA"]
        prices = [b.close for b in alpha]
        self.assertGreater(prices[-1], fmean(prices[-50:]))
        self.assertGreater(fmean(prices[-50:]), fmean(prices[-200:]))
        self.assertGreater(prices[-1], prices[-64])
        self.assertGreater(fmean(b.volume * b.close for b in alpha[-20:]), 10_000_000)
        thin = series["NSE:SPL_THIN"]
        self.assertLess(fmean(b.volume * b.close for b in thin[-20:]), 10_000_000)
        down = series["NSE:SPL_FALL"]
        self.assertLess(down[-1].close, down[0].close)
        wild = series["NSE:SPL_WILD"]
        self.assertGreater(stdev(b.close / b.open for b in wild), 0.02)
