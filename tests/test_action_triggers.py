"""Corporate-action factors must survive the signal, size and execution clocks."""

import unittest
from datetime import date
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from math import inf, nextafter

from stock_pick_lab.economics import _terms, capture_choices, evaluate_choices
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.picks import _check_extension, _extension
from stock_pick_lab.research import protection_levels
from tests.test_horizon_sale import action, bar, history


def adjusted(width=17, *, bonus=False, selector="legacy"):
    data = history(90)
    i = 252 if selector == "full" else 199
    action(data, i - 199, kind="bonus" if bonus else "split", numerator=2 if bonus else 3, denominator=1)
    # In the original units, 12 regular ranges and one special range sum
    # to 210 (legacy) or 140 (full). The ex-date itself contributes zero.
    for j, item in enumerate(data["bars"][::2]):
        if j < i:
            close = min(300, 300 + (j - i + 14) / 24)
            high = close
            if i - 13 <= j < i:
                high += (140 if selector == "full" else 210) - 12 * width if j == i - 13 else width
            item.update(close=close, open=close, high=high, low=close)
        else:
            item.update(close=100, open=100, high=100, low=100)
    return data, i


def original(data, i, selector="legacy"):
    as_of = date.fromisoformat(data["sessions"][-1]["date"])
    market = Evidence(_Manifest(data), as_of, None).market(selector=selector)
    row, = market.candidates(i)
    history = market.signal_series(i)[row["ticker"]]
    window = [history[d] for d in market.sessions[i-20:i+1]]
    return market, row, window


class ActionTriggerTests(unittest.TestCase):
    def test_exact_limit_is_eligible_and_one_raw_price_step_above_is_rejected(self):
        for selector, width in (("legacy", 17), ("legacy", 16), ("full", 11), ("full", 10)):
            for bonus in (False, True):
                data, i = adjusted(width, selector=selector, bonus=bonus)
                item = data["bars"][2 * (i - 13)]
                high = item["high"]
                for quote, eligible in ((nextafter(high, 0), True), (high, True), (nextafter(high, inf), False)):
                    with self.subTest(selector=selector, width=width, bonus=bonus, quote=quote):
                        item["high"] = quote
                        with localcontext(prec=4) as ctx:
                            ctx.traps[Inexact] = True
                            market, row, window = original(data, i, selector)
                            multiple = 2 if selector == "legacy" else 3
                            levels = protection_levels(window, multiple)
                            excess = (Fraction(str(quote)) - high) / 3 / 14
                            self.assertEqual(levels, (90 - multiple * excess, 120 + 2 * multiple * excess))
                            self.assertEqual(row["status"] == "WATCH", eligible)
                            self.assertEqual(row["features"]["atr_14"], float(Fraction(10, multiple) + excess))
                            if eligible:
                                plan, = capture_choices(market, index=i)["choices"]
                                self.assertEqual(plan["reason"], "conditional_open")

    def test_entry_stop_and_adjusted_target_use_original_trigger_on_ambiguous_bar(self):
        for opening, high, low, reason in ((33, 39, 29, "stop"), (39, 40, 29, "target"), (33, 39, 30, "target")):
            data, i = adjusted(16)
            bar(data, 1, open=99.9, high=101, low=99)
            action(data, 2, kind="split", numerator=3, denominator=1)
            bar(data, 2, open=33, high=35, low=32, close=33)
            action(data, 3, kind="dividend", amount=1, pay_date=data["sessions"][202]["date"],
                   settled_at=data["sessions"][202]["close"])
            bar(data, 3, open=opening, high=high, low=low, close=33)
            market, row, window = original(data, i)
            levels = protection_levels(window, 2)
            sale = replay_sale(market, row, market.sessions[i], market.sessions[i+1:i+16],
                               _terms(market, None, 10000), 10000, levels)
            self.assertEqual((sale["reason"], sale["day"]), (reason, data["sessions"][202]["date"]))
            self.assertEqual(sale["distributions"], sale["quantity"] * 3)
            self.assertEqual(sale["exit_quantity"], sale["quantity"] * 3)
            self.assertEqual(sale["attempts"][0]["raw"], 29 if reason == "stop" else 39)

    def test_extension_threshold_includes_the_exact_pre_action_range(self):
        data, i = adjusted(16)
        _, _, window = original(data, i)
        item = _extension(window)
        self.assertEqual(item["atr_14"], 5)
        _check_extension(window, item)

    def test_horizon_and_five_session_stop_at_exact_touch(self):
        data, i = adjusted(16)
        bar(data, 1, open=99.9, high=101, low=99)
        bar(data, 2, open=100, high=101, low=90)
        market, row, window = original(data, i)
        levels = protection_levels(window, 2)
        sale = replay_sale(market, row, market.sessions[i], market.sessions[i+1:i+16],
                           _terms(market, None, 10000), 10000, levels)
        result, = evaluate_choices(market, capture_choices(market, index=i))["outcomes"]
        self.assertEqual(sale["reason"], "stop")
        self.assertEqual(result["reason"], "stop")
        self.assertEqual(sale["exit"], float(Decimal(".9995") * 90))

    def test_a_rounded_stop_is_not_an_early_sale(self):
        data, i = adjusted(6)
        bar(data, -13, high=nextafter(312, inf))
        bar(data, 1, open=99.9, high=101, low=99)
        bar(data, 2, high=101, low=96)
        bar(data, 3, high=109, low=99)
        bar(data, 5, high=101, low=99)
        market, row, window = original(data, i)
        levels = protection_levels(window, 2)
        self.assertEqual(row["stop"], 96)
        self.assertLess(levels[0], 96)
        sale = replay_sale(market, row, market.sessions[i], market.sessions[i+1:i+16],
                           _terms(market, None, 10000), 10000, levels)
        result, = evaluate_choices(market, capture_choices(market, index=i))["outcomes"]
        self.assertEqual(sale["reason"], "target")
        self.assertEqual(result["reason"], "time")
