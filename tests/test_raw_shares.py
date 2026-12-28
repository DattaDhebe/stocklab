"""A manually supplied Bar must meet the same raw share contract as a CSV quote."""

import unittest
from dataclasses import replace
from decimal import Decimal

from stock_pick_lab.coverage import decision_gap
from stock_pick_lab.demo import DEMO_MARKETS, _generate
from stock_pick_lab.replay import backtest
from stock_pick_lab.research import Market
from tests.test_replay import Tape


class RawShareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.benchmark = DEMO_MARKETS["us"]
        cls.bars = [b for b in _generate("us") if b.key in (cls.benchmark, "XNAS:ALPHA")]
        cls.end = cls.bars[-1].date
        cls.bars[-1] = replace(cls.bars[-1], volume=10**9)
        cls.bars += [replace(b, symbol="BETA") for b in cls.bars if b.symbol == "ALPHA"]

    def market(self, volume, offset=-1, selector="legacy", ticker="XNAS:ALPHA"):
        bars = self.bars.copy()
        index = [i for i, b in enumerate(bars) if b.key == ticker][offset]
        bars[index] = replace(bars[index], volume=volume)
        return Market(bars, self.end, self.benchmark, selector=selector)

    def test_invalid_stock_held_out_individually_and_counted_in_coverage(self):
        for selector in ("legacy", "full"):
            for shares in (100000.5, 1.0, True, False, -5, 10**18):
                with self.subTest(selector=selector, shares=shares):
                    m = self.market(shares, -2, selector)
                    row = m.explain("XNAS:ALPHA")
                    self.assertEqual(row["status"], "NO_TRADE")
                    self.assertEqual(row["reasons"], ["invalid_volume"])
                    self.assertEqual(row["features"], {})
                    self.assertEqual(row["history"]["break_reason"], "invalid_volume")
                    self.assertEqual(row["history"]["usable_tail"], 1)
                    self.assertEqual(m.health()["complete_histories"], 1)
                    self.assertEqual(m.analyze("XNAS:BETA")["status"], "WATCH")
                    i = len(m.sessions) - 1
                    gap = decision_gap(m, i, m.candidates(i), 1)
                    self.assertEqual(gap["affected_listings"], 1)
                    self.assertEqual(gap["reasons"], ["invalid_volume"])
                    self.assertEqual(m.overview()["breadth_population"], 2)

    def test_digest_stays_safe_on_unusable_input_and_prefixes_are_unchanged(self):
        valid = self.market(10**18 - 1)
        self.assertEqual(valid.analyze("XNAS:ALPHA")["status"], "WATCH")
        cutoff = valid.sessions[-2]
        ids = {valid.context()["input_id"]}
        for shares in (float("nan"), float("inf"), Decimal(1), 10**5000, None, "1", []):
            with self.subTest(type=type(shares)):
                m = self.market(shares)
                row = m.analyze("XNAS:ALPHA")
                self.assertEqual(row["reasons"], ["invalid_volume"])
                self.assertNotIn(row["context"]["input_id"], ids)
                ids.add(row["context"]["input_id"])
                self.assertEqual(m.input_digest(cutoff), valid.input_digest(cutoff))
                self.assertEqual(m.candidates(len(m.sessions) - 2), valid.candidates(len(m.sessions) - 2))

    def test_zero_stock_is_inactive_but_zero_index_is_valid(self):
        m = self.market(0)
        self.assertIn("inactive_session", m.analyze("XNAS:ALPHA")["reasons"])
        self.assertEqual(m.analyze("XNAS:BETA")["status"], "WATCH")
        self.assertEqual(m.overview()["benchmark_sessions_matched"], len(m.sessions))
        tape = Tape(1)
        tape.bar(0, volume=0)
        self.assertEqual(backtest(tape, 1, 1, 0)["picks"]["outcomes"], {"missing_or_inactive_bar": 1})

    def test_invalid_index_suppresses_only_dependent_windows(self):
        m = self.market(True, ticker=self.benchmark)
        self.assertEqual(m.screen()["watch_count"], 0)
        self.assertIn("benchmark_gap", m.analyze("XNAS:ALPHA")["reasons"])
        self.assertEqual(m.overview()["benchmark_sessions_matched"], len(m.sessions) - 1)
        self.assertIn("benchmark_gap", decision_gap(m, len(m.sessions) - 1, [], 0)["reasons"])
        older = self.market(True, -65, ticker=self.benchmark)
        self.assertEqual(older.screen()["watch_count"], 2)
        self.assertEqual(older.overview()["regime"]["diagnostic"], "unavailable")

    def test_split_adjusted_fractions_use_corresponding_raw_history(self):
        adjusted = self.market(500.5, -3)
        adjusted._raw = self.market(1001, -3).series
        self.assertEqual(adjusted.analyze("XNAS:ALPHA")["status"], "WATCH")
        self.assertEqual(adjusted.health()["complete_histories"], 2)

    def test_replay_invalid_stock_keeps_slot_unresolved_until_exit(self):
        for bad in (True, False, -5, 100000.5, 10**18):
            for at in (0, 1):
                with self.subTest(bad=bad, at=at):
                    tape = Tape(2)
                    tape.bar(at, close=101, volume=bad)
                    result = backtest(tape, 1, 2, 0)
                    for arm in ("picks", "watch_pool"):
                        self.assertEqual(result[arm]["outcomes"], {"invalid_volume": 1})
                        self.assertEqual(result[arm]["unresolved"], 1)
                        self.assertIsNone(result[arm]["total_return_pct"])
                    self.assertEqual(result["recent_picks"][0]["entry"], 100 if at else None)
        tape = Tape(2)
        tape.bar(0, high=120)
        tape.bar(1, volume=-5)
        self.assertEqual(backtest(tape, 1, 2, 0)["picks"]["outcomes"], {"target": 1})

    def test_replay_invalid_benchmark_keeps_valid_pick_unpaired(self):
        for at in (0, 1):
            tape = Tape(2, benchmark=self.benchmark)
            tape.bar(at, self.benchmark, volume=False)
            result = backtest(tape, 1, 2, 0)
            self.assertEqual(result["picks"]["resolved_trades"], 1)
            self.assertIsNone(result["benchmark"]["total_return_pct"])
            self.assertEqual(result["vs_benchmark"]["matched_windows"], 0)
            tape.bar(at, self.benchmark, volume=0)
            self.assertEqual(backtest(tape, 1, 2, 0)["vs_benchmark"]["matched_windows"], 1)
