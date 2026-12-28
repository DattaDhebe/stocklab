"""Validate raw daily prices before using them in rankings or market breadth."""

import json
import unittest
from dataclasses import replace
from decimal import Decimal
from math import inf, nextafter

from stock_pick_lab.coverage import decision_gap
from stock_pick_lab.demo import DEMO_MARKETS, _generate
from stock_pick_lab.market_conditions import _breadth, market_conditions
from stock_pick_lab.peer_context import peer_context
from stock_pick_lab.research import Market
from tests import test_peer_context as peers
from tests.test_market_conditions import _view, dual


class PriceInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.benchmark = DEMO_MARKETS["us"]
        cls.ticker = "XNAS:ALPHA"
        cls.bars = [b for b in _generate("us") if b.key in (cls.benchmark, cls.ticker)]
        cls.end = cls.bars[-1].date
        cls.bars[-1] = replace(cls.bars[-1], volume=10**9)
        cls.bars.extend([replace(b, symbol="BETA") for b in cls.bars if b.key == cls.ticker])

    def market(self, offset=-1, *, selector="legacy", name=None, **fields):
        bars = self.bars.copy()
        i = [i for i, bar in enumerate(bars) if bar.key == (name or self.ticker)][offset]
        bars[i] = replace(bars[i], **fields)
        return Market(bars, self.end, self.benchmark, selector=selector)

    def test_bad_range_keeps_listing_and_denominator_but_withholds_rank(self):
        for selector in ("full", "legacy"):
            for fields in ({"open": 1}, {"close": 1}, {"high": 1}, {"low": 1e12}):
                with self.subTest(selector=selector, fields=fields):
                    m = self.market(-2, selector=selector, **fields)
                    row = m.explain(self.ticker)
                    self.assertEqual(row["reasons"], ["invalid_ohlc"])
                    self.assertEqual(row["status"], "NO_TRADE")
                    self.assertEqual(row["features"], {})
                    self.assertEqual(row["history"]["break_reason"], "invalid_ohlc")
                    self.assertEqual(row["history"]["usable_tail"], 1)
                    self.assertEqual(m.health()["complete_histories"], 1)
                    self.assertEqual(m.analyze("XNAS:BETA")["status"], "WATCH")
                    i = len(m.sessions) - 1
                    gap = decision_gap(m, i, m.candidates(i), 1)
                    self.assertEqual(gap["affected_listings"], 1)
                    self.assertEqual(gap["reasons"], ["invalid_ohlc"])
                    self.assertEqual(m.overview()["breadth_population"], 2)

    def test_invalid_close_never_leaks_into_json_or_changes_an_earlier_decision(self):
        valid = self.market()
        cutoff = valid.sessions[-2]
        reference = valid.input_digest(cutoff)
        ids = {valid.context()["input_id"]}
        for close in (True, float("nan"), inf, -inf, None, [], 10**5000, Decimal(1), "1"):
            with self.subTest(kind=type(close)):
                m = self.market(close=close)
                row = m.analyze(self.ticker)
                self.assertEqual(row["reasons"], ["invalid_ohlc"])
                self.assertIsNone(row["close"])
                json.dumps(row, allow_nan=False)
                self.assertNotIn(row["context"]["input_id"], ids)
                ids.add(row["context"]["input_id"])
                self.assertEqual(m.input_digest(cutoff), reference)

    def test_price_bounds_are_inclusive_and_locked_bars_are_valid_observations(self):
        for quote in (1e-8, 1e12, 1, nextafter(1e-8, 0), nextafter(1e12, inf)):
            with self.subTest(quote=quote):
                m = self.market(-2, high=quote, low=quote, open=quote, close=quote)
                history = m.explain(self.ticker)["history"]
                valid = 1e-8 <= quote <= 1e12
                self.assertEqual(history["break_reason"], None if valid else "invalid_ohlc")

    def test_invalid_index_counted_only_in_dependent_windows(self):
        m = self.market(name=self.benchmark, high=1)
        self.assertEqual(m.screen()["watch_count"], 0)
        self.assertIn("benchmark_gap", m.analyze(self.ticker)["reasons"])
        self.assertEqual(m.overview()["benchmark_sessions_matched"], len(m.sessions) - 1)
        self.assertIn("benchmark_gap", decision_gap(m, len(m.sessions) - 1, [], 0)["reasons"])
        older = self.market(-65, name=self.benchmark, low=1e12)
        self.assertEqual(older.screen()["watch_count"], 2)
        self.assertEqual(older.overview()["regime"]["diagnostic"], "unavailable")

    def test_invalid_index_with_good_close_cannot_support_an_index_rule(self):
        m = _view(dual())
        prefix = m.at(252)
        raw, day = prefix.raw_bars, prefix.sessions[2]
        for role in ("benchmark", "market_index"):
            for fields in ({"volume": True}, {"high": 1}):
                with self.subTest(role=role, fields=fields):
                    prefix.raw_bars = [replace(b, **fields) if b.date == day and b.key == getattr(prefix, role)
                                       else b for b in raw]
                    result = market_conditions(m, 252)
                    self.assertEqual(result["status"], "unavailable")
                    self.assertEqual(result["reasons"], [role + "_gap"])
                    self.assertEqual(result["indices"][role]["first_missing"], str(day))
                    self.assertIsNone(result["indices"][role]["close"])

    def test_derived_quotes_can_fall_outside_the_raw_input_interval(self):
        m = self.market(-5, open=1e-10, high=1e-10, low=1e-10, close=1e-10)
        m._raw = self.market().series
        self.assertNotIn("invalid_ohlc", m.analyze(self.ticker)["reasons"])
        self.assertEqual(m.health()["complete_histories"], 2)

    def test_damaged_peer_is_visible_but_cannot_contribute_to_breadth(self):
        m = peers.history(peers.panel(3))
        prefix = m.at(252)
        prefix.raw_bars = [replace(b, low=b.high + 1) if b.key == peers.key(0) and b.date == prefix.sessions[5]
                           else b for b in prefix.raw_bars]
        report = peer_context(m, 253, peers.targets(0, 1, 2))
        self.assertEqual(report["listings"][peers.key(0)]["reason"], "history_gap")
        breadth = _breadth(prefix)
        self.assertEqual((breadth["population"], breadth["measured"]), (3, 2))
        self.assertEqual(breadth["excluded"], {"history_gap": 1})
