"""Check outstanding intraday exits against the submitted lot and actual receipt sequence."""

import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab.intraday import _Bar, audit_intraday, demo_intraday
from stock_pick_lab.minute_account import _Account, simulate_day
from stock_pick_lab.minute_panel import Candidate, Minute, Session

START = datetime(2025, 7, 7, 10, tzinfo=UTC)
STOCK = "XTEST:COAST"
TICK = 10**8
CAPITAL = 50_000 * TICK
MINUTE = 60_000_000


def observed(price=100, *, low=None, high=None, volume=200_000, receipt=1):
    bar = _Bar(price * TICK, (high or price) * TICK, (low or price) * TICK, price * TICK, volume)
    return Minute(bar, 1 if volume else None, receipt)


def simulate(changes, *, strict=True, signals=(105,), reserve=30, start=START):
    rows = tuple(changes.get(i, observed()) for i in range(150))
    candidates = {i: [Candidate(STOCK, i, "momentum", 100 * TICK, 96 * TICK, 110 * TICK, 10**13, Fraction(2))]
                  for i in signals}
    session = Session(str(start.date()), start, start + timedelta(minutes=len(rows)),
                      {STOCK: rows}, candidates, {})
    panel = SimpleNamespace(fixed_fee=0, cost_bps=0, lots={STOCK: 1})
    return simulate_day(panel, session, CAPITAL, ranking="technical", stress=1, delay=1, reserve=reserve,
                        retry_after_receipt=strict)


def exits(result):
    return [event for event in result.events if event["kind"] == "sell"]


class PendingExitTests(unittest.TestCase):
    def test_retry_waits_for_purchase_and_earlier_marks_but_never_reclassifies_a_rebound(self):
        for late in (111, 112):
            for delta, released in ((-1, 116), (0, 117), (1, 117)):
                with self.subTest(late=late, delta=delta):
                    changes = {
                        late: observed(receipt=(115 - late) * MINUTE + delta),
                        113: observed(low=94, volume=1),
                        114: observed(125), 115: observed(120), 116: observed(114), 117: observed(91),
                    }
                    standing = simulate(changes, strict=False)
                    self.assertEqual((exits(standing)[-1]["minute"], standing.sales[0].gross), (114, 1250 * TICK))
                    result = simulate(changes)
                    attempts = exits(result)
                    self.assertEqual(attempts[-1]["minute"], released)
                    boundary = START + timedelta(minutes=116, microseconds=delta)
                    self.assertEqual({e["retry_after"] for e in attempts[1:]}, {boundary.isoformat()})
                    self.assertEqual({(e["trigger"], e["trigger_minute"]) for e in attempts}, {("stop", 113)})
                    self.assertTrue(all(e["fee"] == 0 and e["cash"] == CAPITAL - 5000 * TICK
                                        for e in attempts[:-1]))
                    self.assertEqual(result.sales[0].net, (14 if released == 116 else -9) * 50 * TICK)
                    self.assertEqual(result.cash, CAPITAL + result.sales[0].net)

    def test_target_cannot_sell_on_an_early_stop_or_await_each_later_failed_retry(self):
        changes = {111: observed(receipt=3 * MINUTE), 112: observed(high=111, volume=1),
                   113: observed(95), 114: observed(91, volume=0, receipt=60 * MINUTE),
                   115: observed(80), 116: observed(117)}
        result = simulate(changes)
        visits = exits(result)
        self.assertEqual((visits[-1]["minute"], visits[-1]["trigger_minute"]), (116, 112))
        self.assertEqual((visits[-1]["trigger"], visits[-1]["price"]), ("target", 110 * TICK))
        self.assertEqual(result.sales[0].available, START + timedelta(minutes=175))
        self.assertEqual(result.sales[0].net, 500 * TICK)

    def test_same_minute_liquidation_refusal_records_the_protection_it_also_blocked(self):
        for protection, low in (("stop", 93), ("target", 99)):
            for strict in (False, True):
                result = simulate({120: observed(low=low, high=115, volume=1), 121: observed(123),
                                   122: observed(123)}, strict=strict)
                first, *retries = exits(result)
                self.assertEqual(first["trigger"], "liquidation")
                self.assertEqual(first.get("blocked_protection"), protection)
                self.assertEqual(first["status"], "rejected")
                self.assertEqual({(v["trigger"], v["trigger_minute"]) for v in retries}, {(protection, 120)})
                self.assertEqual(retries[-1]["minute"], 122 if strict else 121)
                self.assertEqual(retries[-1]["price"], (123 if protection == "stop" else 110) * TICK)

    def test_late_entry_can_leave_an_unknown_sale_after_a_rebound(self):
        result = simulate({111: observed(receipt=41 * MINUTE), 112: observed(low=95, volume=1),
                           120: observed(128)}, signals=(105, 115), reserve=10)
        self.assertEqual(result.unresolved, [STOCK])
        self.assertEqual(result.sales, [])
        self.assertTrue(all(e["status"] == "rejected" and e["fee"] == 0 for e in exits(result)))
        self.assertEqual(result.cash, CAPITAL - 5000 * TICK)
        self.assertEqual(result.available, START + timedelta(minutes=153))
        self.assertEqual([e["reason"] for e in result.events if e["signal"] == 115], ["slot_busy"])

    def test_unresolved_second_purchase_keeps_the_first_sale_and_its_receipt(self):
        first = {112: observed(high=111)}
        stalled = {**first, **{i: observed(volume=0) for i in range(122, 150)}}
        for strict in (False, True):
            with self.subTest(strict=strict):
                closed = simulate(first, reserve=10, strict=strict)
                day = simulate(stalled, signals=(105, 115), reserve=10, strict=strict)
                self.assertEqual([sale.net for sale in closed.sales], [500 * TICK])
                self.assertEqual(day.sales, closed.sales)
                self.assertEqual(day.unresolved, [STOCK])
                buys = [e for e in day.events if e["kind"] == "buy" and e["status"] == "filled"]
                self.assertEqual([e["signal"] for e in buys], [105, 115])
                self.assertEqual(day.cash, closed.cash - buys[1]["quantity"] * buys[1]["price"])
                self.assertGreater(day.available, closed.available)

    def test_a_changed_refusal_or_purchase_cannot_credit_another_lot(self):
        changes = {112: observed(high=112), 122: observed(low=94, volume=1), 123: observed(118),
                   124: observed(121)}
        baseline = simulate(changes, signals=(105, 115), reserve=10)
        self.assertEqual([e["trigger"] for e in exits(baseline) if e["status"] == "filled"], ["target", "stop"])
        sell = _Account.sell
        for what in ("purchase", "backdated", "missing", "changed", "shares", "prior", "cleared"):
            def damage(account, i, used, case=what):
                if i == 123:
                    if case == "purchase":
                        account.events[-2]["minute"] = 111
                    elif case == "backdated":
                        account.events[-1].update(minute=109, trigger_minute=109,
                                                  received_at=(START + timedelta(minutes=110)).isoformat())
                    elif case == "missing":
                        account.events.pop()
                    elif case == "shares":
                        account.held.quantity += 1
                    elif case == "prior":
                        return sell(account, i - 1, used)
                    elif case == "cleared":
                        account.held.protection = None
                    else:
                        account.events[-1]["trigger"] = "target"
                return sell(account, i, used)

            with (self.subTest(what=what), patch.object(_Account, "sell", damage), self.assertRaises(ValueError)):
                simulate(changes, signals=(105, 115), reserve=10)

    def test_retry_clock_needs_an_exact_aware_segment_boundary(self):
        for start in (START.replace(tzinfo=None), START.replace(second=1), START.replace(microsecond=1)):
            with self.subTest(start=start), self.assertRaises(ValueError):
                simulate({112: observed(low=95, volume=1)}, start=start)

    def test_direct_replay_does_not_round_fractional_or_accept_impossible_receipt_delays(self):
        for value in (False, 0.001, 1.0, -1, 1440 * MINUTE + 1):
            for i in (109, 111, 112, 113):
                with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                    simulate({i: observed(receipt=value)})
        for value in (-1, True, 0.0001, MINUTE):
            with self.subTest(opened=value), self.assertRaises(ValueError):
                simulate({110: observed()._replace(open_us=value)})

    def test_exact_zero_padding_cannot_hide_a_later_exchange_or_setup_receipt(self):
        for venue in ("india", "uk", "us", "japan"):
            data = demo_intraday(venue)
            baseline = audit_intraday(data)
            for field in ("decision_utc", "attempt_utc", "signal_end"):
                original = data[field]
                data[field] = original[:-6] + ".000000000" + original[-6:]
                self.assertEqual(audit_intraday(data), baseline)
                for suffix in (".000000001" + original[-6:], "+04:60"):
                    data[field] = original[:-6] + suffix
                    with self.assertRaises(ValueError):
                        audit_intraday(data)
                data[field] = original
