"""The volume budget covers both legs and resets only on a later bar."""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.economics import _fill, _size
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.minute_account import simulate_day
from stock_pick_lab.minute_panel import Candidate, Session, _minute
from tests.test_horizon_sale import action, bar, history, inputs


def daily(data, through):
    original = inputs(data, capital=10**11)
    view, row, signal, period, terms, capital, levels = original
    plan = _size(view, row, signal, terms, Decimal(capital))
    five = _fill(view, plan, signal, period[:5], terms)
    funded = _size(view, row, signal, terms, Decimal(capital) / 10, Decimal(capital) / 200)
    lot = HorizonPosition(row, signal, period, terms, funded, levels)
    for day in range(1, through + 1):
        final = lot.advance(view.at(199 + day).market())
        if final["status"] != "holding":
            break
    return five, replay_sale(*original), final


class DailyParticipationTests(unittest.TestCase):
    def test_exit_above_binary_integer_precision_cannot_round_up_the_last_share(self):
        shares, factor = 91_000_000, 100_000_000
        required = shares * factor
        self.assertGreater(required, 2**53)
        for short, status in ((1, "unresolved"), (0, "completed")):
            data = history(lot_size=100)
            for i in (0, 1):
                bar(data, i, volume=100 * shares)
            action(data, 2, kind="split", numerator=factor, denominator=1)
            bar(data, 2, open=1e-6, high=1.01e-6, low=9.5e-7, close=1e-6, volume=100 * required - short)
            five, isolated, funded = daily(data, 2)
            self.assertEqual(five.status, status)
            self.assertIs(five.profit is None, bool(short))
            for sale in (isolated, funded):
                self.assertEqual((sale["status"], sale["quantity"]), (status, shares))
                self.assertEqual(sale["exit_quantity"], None if short else required)
                self.assertIs(sale["net_pnl"] is None, bool(short))
            for attempt in (five.exit_capacity, isolated["attempts"][0], funded["attempts"][0]):
                self.assertEqual(attempt["required_shares"], required)
                self.assertEqual(attempt["available_shares"], required - short)
                self.assertEqual(attempt["blocked_by"], "volume" if short else None)

    def test_opening_split_converts_the_prior_volume_before_rounding_to_lots(self):
        for volume, qty in ((1999, 20), (2000, 30)):
            data = history(lot_size=10)
            bar(data, 0, volume=volume)
            action(data, 1, kind="split", numerator=3, denominator=2)
            bar(data, 1, open=66.67, high=68, low=63, close=65, volume=6000)
            five, isolated, funded = daily(data, 1)
            self.assertEqual((five.quantity, isolated["quantity"], isolated["prior_volume_cap"]), (qty,) * 3)
            self.assertEqual((five.status, isolated["status"]), ("completed",) * 2)
            # The pre-sized account cannot resize 15 shares to an acceptable lot.
            self.assertEqual(funded["reason"], "unsupported_split" if volume == 1999 else "stop")
            self.assertEqual(funded["quantity"], 0 if volume == 1999 else 30)

    def test_one_share_short_at_target_then_again_on_split_adjusted_retry(self):
        data = history(lot_size=10)
        bar(data, 0, volume=9000)
        bar(data, 1, high=108, volume=17999)
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=51, high=52, low=49, close=50, volume=17999)
        bar(data, 3, open=52, high=53, low=50, close=51, volume=18000)
        _, isolated, funded = daily(data, 3)
        for sale in (isolated, funded):
            self.assertEqual((sale["reason"], sale["quantity"], sale["exit_quantity"]), ("target_retry", 90, 180))
            self.assertEqual([(r["required_shares"], r["available_shares"], r["blocked_by"])
                              for r in sale["attempts"]], [(90, 89, "volume"), (180, 179, "volume"), (180, 180, None)])
            self.assertEqual(sale["exit"], 51.974)


class MinuteParticipationTests(unittest.TestCase):
    def test_thousandth_share_rounding_combines_both_legs_then_resets_on_retries(self):
        cash, qty = 10**23, 400_000_000_000_000
        ticker = "XTEST:A"
        panel = SimpleNamespace(cost_bps=0, fixed_fee=0, lots={ticker: 100})
        start = datetime(2025, 1, 8, 8, tzinfo=UTC)
        setup = Candidate(ticker, 105, "momentum", 25_000_000, 24_500_000, 26_000_000, 10**10, Fraction(2))
        budget = qty * 1000
        for delay in (0, 1):
            for volume in (budget - 1, 2 * budget - 1, 2 * budget):
                bars = [_minute(.25, .25, .25, .25, budget, 1, 1)] * 150
                i = 110 + delay
                bars[i] = _minute(.25, .26, .25, .25, volume, 1, 1)
                bars[i + 1] = _minute(.25, .25, .25, .25, budget - 1, 1, 1)
                bars[i + 2] = _minute(.255, .255, .255, .255, budget, 1, 1)
                session = Session(str(start.date()), start, start + timedelta(minutes=150),
                                  {ticker: tuple(bars)}, {105: [setup]}, {})
                day = simulate_day(panel, session, cash, ranking="technical", stress=1, delay=delay,
                                   reserve=10, retry_after_receipt=True)
                _, buy, *sales = day.events
                self.assertEqual((buy["quantity"], buy["capacity"]), (qty, volume // 1000))
                self.assertFalse(day.unresolved)
                self.assertEqual(day.cash, cash + sum(s.net for s in day.sales))
                if volume < budget:
                    self.assertEqual((buy["reason"], buy["cash"]), ("participation", cash))
                    self.assertFalse(day.sales or sales)
                    continue
                self.assertEqual(len(day.sales), 1)
                self.assertEqual([s["capacity"] for s in sales],
                                 [qty] if volume == 2 * budget else [qty - 1, qty - 1, qty])
                for attempt in sales[:-1]:
                    self.assertEqual((attempt["reason"], attempt["cash"]), ("participation", buy["cash"]))
                self.assertEqual(sales[-1]["quantity"], qty)
                self.assertEqual(day.sales[0].net, qty * (1_000_000 if len(sales) == 1 else 500_000))
