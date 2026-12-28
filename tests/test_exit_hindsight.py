"""Retrospective opening opportunities on original, non-winning swing holds."""

import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Inexact, localcontext

from stock_pick_lab.exit_hindsight import opening_history
from stock_pick_lab.horizon_sale import replay_sale
from tests.test_horizon_sale import action, bar, history, inputs


def inspect(data, *, retry=False, **kwargs):
    args = inputs(data, **kwargs)
    sale = replay_sale(*args, retry_after_receipt=retry)
    original = deepcopy(sale)
    result = opening_history(*args, sale)
    assert sale == original
    return result


class OpeningHistoryTests(unittest.TestCase):
    def check(self, actual, count, rose=False, profitable=False):
        self.assertEqual(actual, {"eligible_openings": count, "above_entry": rose, "above_break_even": profitable})
        self.assertIs(type(actual["eligible_openings"]), int)
        self.assertIs(actual["above_entry"], rose)
        self.assertIs(actual["above_break_even"], profitable)

    def test_only_openings_after_purchase_through_the_intraday_exit(self):
        data = history()
        bar(data, 2, open=101, high=102, low=95)
        self.check(inspect(data), 1, True, True)
        bar(data, 2, open=100)
        bar(data, 3, open=107, high=109)
        self.check(inspect(data), 1)
        bar(data, 1, low=95)
        self.check(inspect(data), 0)

    def test_time_exit_counts_the_final_open_with_slippage_and_both_invoices(self):
        for opening, rise, gain in ((100.1, False, False), (100.2, True, False), (100.4, True, True)):
            data = history()
            bar(data, 15, open=opening)
            self.check(inspect(data), 14, rise, gain)
        self.check(inspect(data, multiple=2), 14, True)
        line = {"name": "ticket", "increment": .01, "fixed": 12}
        data = history(cost_bps=0, charges={"version": 2, "buy": [line], "sell": [line],
                                         "session": [dict(line, name="daily", fixed=4)]})
        # The opening clears a single daily charge, but a later exit pays the charge twice.
        bar(data, 2, open=100.41)
        self.check(inspect(data), 14, True)
        self.check(inspect(data, capital=20000), 14, True, True)

    def test_trigger_and_retry_openings_are_never_discretionary(self):
        for opening in (94, 96):
            data = history()
            bar(data, 2, open=opening, low=opening)
            self.check(inspect(data), 0)
        data = history()
        bar(data, 2, open=101, high=108, limit_down=90, limit_up=108)
        bar(data, 3, open=100.1)
        for retry in (False, True):
            self.check(inspect(data, retry=retry), 0)
        line = {"name": "ticket", "increment": .01, "fixed": 900}
        data = history(cost_bps=0, charges={"version": 1, "buy": [], "sell": [line]})
        bar(data, 2, open=108, high=109)
        self.check(inspect(data), 0)
        bar(data, 2, open=107)
        self.check(inspect(data), 1, True)

    def test_opening_requires_range_capacity_and_both_prices_inside_limits(self):
        data = history()
        bar(data, 2, open=101, high=101, low=101, close=101)
        bar(data, 3, open=101, volume=0)
        bar(data, 4, open=101, volume=9899)
        bar(data, 5, open=101, limit_down=90, limit_up=101)
        bar(data, 6, open=101, high=102, low=101, close=101, limit_down=100.98, limit_up=110)
        bar(data, 7, open=96, low=95)
        self.check(inspect(data), 0)
        bar(data, 4, volume=9900)
        self.check(inspect(data), 1, True, True)

    def test_split_changes_execution_capacity_and_proceeds(self):
        data = history()
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=50.4, high=51, low=49, close=50, volume=19799)
        bar(data, 3, open=48, high=49, low=47, close=48)
        self.check(inspect(data), 0)
        bar(data, 2, volume=19800)
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            self.check(inspect(data), 1, True, True)

    def test_only_cash_confirmed_before_the_open_counts_and_never_as_a_price_rise(self):
        for delay in (-1, 0, 1):
            data = history()
            session = data["sessions"][201]
            opening = datetime.fromisoformat(session["open"])
            action(data, 2, kind="dividend", amount=1, pay_date=session["date"],
                   settled_at=(opening - timedelta(minutes=1)).isoformat(),
                   settlement_reviewed_at=(opening + timedelta(microseconds=delay)).isoformat())
            bar(data, 2, open=99.5, high=100, low=94.5, close=99)
            self.check(inspect(data), 1, False, delay < 0)

    def test_rejects_an_unrelated_incomplete_profitable_or_changed_hold(self):
        data = history()
        args = inputs(data)
        sale = replay_sale(*args)
        for change in ({"day": sale["entry_day"]}, {"quantity": 1}, {"status": "unresolved"},
                       {"net_pnl": 0}, {"buy_charges": {}}, {"reason": "stop"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                opening_history(*args, dict(sale, **change))
        bar(data, 2, low=95)
        with self.assertRaises(ValueError):
            opening_history(*inputs(data), sale)
        with self.assertRaises(ValueError):
            inspect(history(90))
        bar(data, 2, high=108, low=99)
        with self.assertRaises(ValueError):
            inspect(data)
