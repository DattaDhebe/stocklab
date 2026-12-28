"""Corporate actions must preserve exact daily trend comparisons on fictional quotes."""

import json
import unittest
from datetime import date
from fractions import Fraction
from math import nextafter

from stock_pick_lab.economics import capture_choices, compare_strategies
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.research import trend_relation
from tests.test_evidence import fixture

KEY = "XNAS:007.A"
# Both triples sum to 900. Dividing the quotes individually by three and
# printing their shortest decimals leaves opposite residuals in the sum.
TRIPLES = ([299.6, 299.6, 300.8], [299.61, 299.65, 300.74])


def _history(prices, *, kind="split", tail=0):
    data = fixture(count=len(prices) + tail)
    for row, price in zip(data["bars"][::2], prices + [100] * tail, strict=True):
        row.update(open=price, high=price + .01, low=price - .01, close=price)
    previous, signal = data["sessions"][len(prices)-2:len(prices)]
    # Dividend reference is the previous close, 300. All three actions
    # therefore express earlier prices in one third of their original units.
    terms = ({"amount": 200} if kind == "dividend" else
             {"numerator": 3 if kind == "split" else 2, "denominator": 1})
    data["actions"] = [{"ticker": KEY, "issuer": "CITY", "kind": kind,
                        "known_at": previous["decision"], "ex_date": signal["date"], **terms}]
    return data


def _view(data):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None)


def _close_tie(triple):
    return [294] * 203 + [300] * 45 + triple + [300, 100]


class AdjustedTrendTests(unittest.TestCase):
    def test_close_ties_are_neutral_for_both_selectors_and_agent_signals(self):
        for kind in ("split", "bonus", "dividend"):
            for triple in TRIPLES:
                source = _view(_history(_close_tie(triple), kind=kind))
                for selector in ("legacy", "full"):
                    with self.subTest(kind=kind, triple=triple, selector=selector):
                        market = source.market(selector=selector)
                        row = market.analyze(KEY)
                        self.assertEqual(trend_relation(row["close"], row["features"]), 0)
                        self.assertIn("trend_filter", row["reasons"])
                        self.assertEqual(market.screen()["watch_count"], 0)
                        self.assertEqual(market.overview()["breadth_at_last_session"]["sma50"]["above"], 0)
                        item, = pick_stocks(market, ticker=KEY, basis="technical")["matches"]
                        self.assertEqual(item["current"]["direction"], "mixed")
                        if selector == "full":
                            rules = row["features"]["daily_rules"]
                            self.assertEqual(rules["trend"], {"entry": False, "exit": False})
                            self.assertFalse(rules["swing_breakout"]["exit"])
                            self.assertTrue(rules["mean_reversion"]["exit"])
                        json.dumps(row, allow_nan=False)

    def test_fast_slow_ties_and_adjacent_prices_with_the_same_display(self):
        for triple in TRIPLES:
            prices = [294] * 53 + triple + [300] * 147 + [300] * 47 + [297, 300, 101]
            for sign in (-1, 0, 1):
                # The fast sum is exactly 5000. Move one earlier close by a
                # single input step, too small to move the displayed SMA200.
                prices[-200] = nextafter(triple[0], triple[0] - sign)
                row = _view(_history(prices)).market(selector="full").analyze(KEY)
                features = row["features"]
                with self.subTest(triple=triple, sign=sign):
                    self.assertEqual(features["sma_50"], features["sma_200"])
                    self.assertEqual(row["status"] == "WATCH", sign > 0)
                    self.assertEqual(features["daily_rules"]["trend"], {"entry": sign > 0, "exit": sign < 0})

    def test_close_vs_two_hundred_and_positional_rule_use_the_same_sum(self):
        for triple in TRIPLES:
            prices = [294] * 53 + triple + [300] * 196 + [100]
            prices[-127:-125] = [299.04, 300.96]
            market = _view(_history(prices)).market(selector="full")
            self.assertEqual(market.overview()["breadth_at_last_session"]["sma200"]["above"], 0)
            rules = market.analyze(KEY)["features"]["daily_rules"]
            self.assertEqual(rules["positional_momentum"], {"entry": False, "exit": False})

    def test_momentum_and_breakout_preserve_a_strict_gain_hidden_by_the_chart(self):
        # 100/3 is strictly below the decimal close, even though both render
        # as the same float. Its neighboring prices exercise both directions.
        for prior in (nextafter(100., 0), 100., nextafter(100., 101.)):
            close = 33.333333333333336
            prices = [98] * 203 + [99.97] * 47 + [99.98, 99.99, close]
            for offset in (-64, -127, -253):
                prices[offset] = prior
            data = _history(prices)
            data["bars"][-4]["high"] = prior
            for bar in data["bars"][1::2]:
                bar.update(open=100, high=100, low=100, close=100)
            source = _view(data)
            growth = Fraction(str(close)) * 3 / Fraction(str(prior)) - 1
            higher = growth > 0
            legacy = source.market().analyze(KEY)
            self.assertEqual(legacy["status"] == "WATCH", higher)
            self.assertEqual(legacy["features"]["relative_strength_63_pct"], float(100 * growth))
            full = source.market(selector="full")
            rules = full.analyze(KEY)["features"]["daily_rules"]
            self.assertEqual(rules["positional_momentum"], {"entry": higher, "exit": not higher})
            self.assertEqual(rules["swing_breakout"]["entry"], higher)
            item, = pick_stocks(full, ticker=KEY, basis="technical")["matches"]
            self.assertEqual(item["current"]["direction"], "rise" if higher else "mixed")

    def test_several_action_ratios_compose_before_evaluating_the_average(self):
        data = _history(_close_tie(TRIPLES[0]))
        # Split by two a week earlier and halve only the intervening quotes.
        first, second = data["sessions"][-8:-6]
        for row in data["bars"][-14:-2:2]:
            for field in ("open", "high", "low", "close"):
                row[field] /= 2
        data["actions"][0]["denominator"] = 2
        data["actions"].append({"ticker": KEY, "issuer": "CITY", "kind": "split", "numerator": 2,
                                "denominator": 1, "known_at": first["decision"], "ex_date": second["date"]})
        row = _view(data).market(selector="full").analyze(KEY)
        self.assertEqual(row["features"]["daily_rules"]["trend"], {"entry": False, "exit": False})

    def test_capture_and_replay_rebuild_original_split_day_without_future_adjustments(self):
        data = _history(_close_tie(TRIPLES[0]), tail=5)
        later = data["sessions"][-2:]
        data["actions"].append({"ticker": KEY, "issuer": "CITY", "kind": "split", "numerator": 2,
                                "denominator": 1, "known_at": later[0]["decision"], "ex_date": later[1]["date"]})
        market = _view(data).market(selector="full")
        self.assertEqual(capture_choices(market, cost_bps=20, index=252)["choices"], [])
        result = compare_strategies(market, cost_bps=20)
        self.assertEqual((result["windows"], result["eligible"], result["excluded"]), (1, 0, 1))
        self.assertEqual(market.series[KEY][market.sessions[251]].close, 300)
        self.assertEqual(market.signal_series(252)[KEY][market.sessions[251]].close, 100)
