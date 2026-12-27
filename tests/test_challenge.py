"""Check the browser challenge against the real fictional-market replay."""

import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import write_demo
from stock_pick_lab.replay import backtest
from stock_pick_lab.research import Market


class ChallengeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional for the browser smoke test")
    def test_challenge_in_english_and_spanish(self):
        script = Path(__file__).with_name("challenge.cjs")
        subprocess.run(["node", str(script)], check=True, timeout=20)

    def test_recorded_replays(self):
        source = Path(__file__).resolve().parents[1] / 'docs' / 'challenge' / 'replays.js'
        data = source.read_text(encoding='utf-8').split('const replays = ', 1)[1]
        recorded = json.loads(data.strip().removesuffix(';'))
        with tempfile.TemporaryDirectory() as directory:
            prices = Path(directory) / 'demo.csv'
            write_demo(prices, 'us')
            market = Market(read_bars(prices), date(2025, 12, 31), 'INDEX:DEMO_US')

        for bps in (20, 40):
            actual = backtest(market, limit=3, horizon=5, cost_bps=bps)
            self.assertEqual(actual['windows'], 50)
            for key in ('picks', 'watch_pool'):
                saved = recorded[str(bps)][key]
                self.assertEqual(saved['wins'], actual[key]['wins'])
                self.assertEqual(saved['trades'], actual[key]['resolved_trades'])
                self.assertEqual(len(saved['returns']), 51)
                self.assertEqual(saved['returns'][0], 0)
                self.assertEqual(saved['returns'][-1], actual[key]['total_return_pct'])
            self.assertGreater(actual['picks']['total_return_pct'], actual['watch_pool']['total_return_pct'])
            self.assertLess(actual['picks']['hit_rate_pct'], actual['watch_pool']['hit_rate_pct'])
        self.assertEqual(recorded['40']['picks']['trades'], 96)
