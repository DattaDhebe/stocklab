"""A diagnostic may filter a view, never rewrite the recorded choices."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.picks import pick_stocks
from tests.test_evidence import fixture


class MomentumPicks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "local.evidence.json"
        self.data = fixture(count=256)
        self.ticker = self.data["listings"][0]["ticker"]
        self.day = date.fromisoformat(self.data["sessions"][-1]["date"])

    def market(self):
        self.path.write_text(json.dumps(self.data))
        return load_evidence(self.path, self.day).market(selector="full")

    def test_dated_changes_cli_and_exclusions(self):
        # The prior close was still rising. A down day changes only the latest RSI.
        self.data["bars"][-2].update(open=123, high=124, low=122, close=123)
        market = self.market()
        base = pick_stocks(market, ticker=self.ticker)
        filtered = pick_stocks(market, ticker=self.ticker, rsi_trend="fading")
        self.assertEqual(base["matches"], filtered["matches"])
        row, = filtered["matches"]
        self.assertEqual(row["previous"]["rsi_momentum"]["status"], "unchanged")
        now = row["current"]["rsi_momentum"]
        self.assertEqual(now["status"], "fading")
        self.assertEqual(now["earlier"], 100)
        self.assertLess(now["change"], 0)
        self.assertNotIn("rsi_momentum", row["current"]["signals"])
        self.assertEqual(pick_stocks(market, rsi_trend="rising")["matched"], 0)
        self.assertEqual(run(parser().parse_args([
            "pick-stocks", "--evidence", str(self.path), "--as-of", str(self.day),
            "--selector", "full", "--ticker", self.ticker, "--rsi-trend", "fading",
        ])), filtered)
        with self.assertRaises(ValueError):
            pick_stocks(market, rsi_trend="buy")

    def test_a_gap_never_becomes_flat_rsi(self):
        del self.data["bars"][-12]
        row, = pick_stocks(self.market(), rsi_trend="unavailable")["matches"]
        self.assertIsNone(row["current"]["rsi_momentum"]["change"])
        self.assertIsNone(row["current"]["levels"])
