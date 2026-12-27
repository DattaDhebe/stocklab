"""Independent one-tick boundaries for recorded and simulated minute setups."""

import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.intraday import _Bar, audit_intraday, demo_intraday
from stock_pick_lab.minute_account import _size, fee, simulate_day
from stock_pick_lab.minute_panel import (
    Candidate,
    Minute,
    _minute,
    _opportunity,
    _session,
)

TICKER = "XTEST:ONE"
START = datetime(2025, 1, 7, 9, tzinfo=UTC)
PRICE = 10**16
DISTANCE = PRICE * 6 // 100


def _setup(extra):
    data = demo_intraday("us")
    # Signal low is 9.75 below the close. Total true range is 14.00000030,
    # making the raw stop distance 10 plus 15/28 of a tick.
    close = (10_000_000_000 + extra) / 10**8
    for i, row in enumerate(data["minutes"]):
        if i < 100:
            row.update(open=99.5, close=99.5, high=99.6, low=99.18999970 if i == 35 else 99.28)
        else:
            row.update(open=99.5, high=close, close=close, low=(9_025_000_000 + extra) / 10**8)
    data["record"].update(label="reversal", stop=(9_000_000_000 + extra - 1) / 10**8,
                          target=(12_000_000_000 + extra + 1) / 10**8)
    return data


def _candidate(stress):
    # One share. At this exact target the net gain and net loss are equal.
    return Candidate(TICKER, 105, "breakout", PRICE, PRICE - DISTANCE,
                     PRICE + DISTANCE + 2 * stress, PRICE * 2000, Fraction(1))


def _cash(stress):
    return 200 * (DISTANCE + stress)


def _terms():
    return SimpleNamespace(cost_bps=0, fixed_fee=1, lots={TICKER: 1})


def _run(terms, row, cash, stress=1, *, entry=PRICE, volume=2000, sizing_volume=2000):
    neutral = Minute(_Bar(PRICE, PRICE, PRICE, PRICE, 2000), 1, 1)
    rows = [neutral] * 150
    rows[110] = Minute(neutral.bar._replace(volume=sizing_volume), 1, 1)
    rows[111] = Minute(_Bar(entry, row.target, entry, entry, volume), 1, 1)
    session = SimpleNamespace(start=START, rows={TICKER: rows}, signals={105: [row]})
    return simulate_day(terms, session, cash, ranking="technical", stress=stress, delay=1, reserve=10)


class RecordedStopTests(unittest.TestCase):
    def test_rounded_record_must_still_respect_signal_loss_ceiling(self):
        with self.assertRaises(ValueError):
            audit_intraday(_setup(9))
        data = _setup(9)
        data["record"].update(attempted=False, label=None, stop=None, target=None)
        self.assertEqual(audit_intraday(data)["reasons"], ["stop_risk"])
        boundary = audit_intraday(_setup(10))
        self.assertEqual((boundary["stop"], boundary["target"]), (90.00000009, 120.00000011))
        self.assertTrue(audit_intraday(_setup(11))["eligible"])

    def test_shared_panel_cannot_rank_a_setup_rejected_by_the_record_audit(self):
        for extra in (9, 10):
            data = _setup(extra)
            bars = [_minute(b["open"], b["high"], b["low"], b["close"], b["volume"], 1, 1)
                    for b in data["minutes"]]
            segment = _session(str(START.date()), START, START + timedelta(minutes=110),
                               {TICKER: bars + bars[-5:]}, 0, 2, _opportunity)
            self.assertEqual(len(segment.signals[105]), int(extra == 10))
            self.assertEqual(segment.excluded, {"stop_risk": 1} if extra == 9 else {})

    def test_rounding_towards_the_close_does_not_erase_a_raw_breach(self):
        data = _setup(2)
        # The extra 14 true-range ticks add a quarter tick to the stop
        # distance, just above the permitted extra fifth of a tick.
        data["minutes"][35]["low"] = 99.18999986
        data["record"].update(attempted=False, label=None, stop=None, target=None)
        self.assertEqual(audit_intraday(data)["reasons"], ["stop_risk"])


class MinuteLimitsTests(unittest.TestCase):
    def test_exact_loss_allowance_and_net_reward_tie_at_both_costs(self):
        for stress in (1, 2):
            terms, row, cash = _terms(), _candidate(stress), _cash(stress)
            self.assertEqual(_size(terms, cash - 1, row, PRICE, stress), (0, "size_below_lot"))
            self.assertEqual(_size(terms, cash, row, PRICE, stress), (1, None))
            self.assertEqual(_size(terms, cash + 1, row, PRICE, stress), (1, None))
            lower = row._replace(target=row.target - 1)
            self.assertEqual(_size(terms, cash, lower, PRICE, stress), (0, "payoff"))
            accepted = _run(terms, row, cash, stress)
            self.assertEqual(accepted.sales[0].net, DISTANCE + stress)
            self.assertEqual(accepted.cash, cash + DISTANCE + stress)
            refused = _run(terms, row, cash, stress, entry=PRICE + 1)
            self.assertEqual(refused.events[0], accepted.events[0])
            self.assertEqual((refused.events[-1]["reason"], refused.cash), ("entry_limits", cash))
            self.assertFalse(refused.sales)

    def test_integer_invoice_and_last_lot_cash_ceiling_with_indivisible_fee(self):
        terms = _terms()
        terms.cost_bps, terms.lots[TICKER] = 1, 10
        price = PRICE + 1
        row = _candidate(1)._replace(close=price, stop=price * 98 // 100)
        for stress in (1, 2):
            invoice = (PRICE * 10 // 20_000 + 1) * stress
            self.assertEqual(fee(terms, price, 10, stress=stress), invoice)
            cash = 10 * (price * 10 + invoice)
            self.assertEqual(_size(terms, cash, row, price, stress), (10, None))
            self.assertEqual(_size(terms, cash - 1, row, price, stress), (0, "size_below_lot"))

    def test_direct_python_replay_cannot_turn_a_one_tick_shortfall_into_a_fill(self):
        terms, row, cash = _terms(), _candidate(1), _cash(1) - 1
        self.assertFalse(_run(terms, row, cash).sales)
        terms.fixed_fee = 1.0
        with self.assertRaises(ValueError):
            _run(terms, row, cash)

    def test_reconstructed_candidate_cannot_bypass_the_signal_stop_ceiling(self):
        row = _candidate(1)._replace(stop=9 * PRICE // 10 - 1, target=PRICE * 115 // 100)
        day = _run(_terms(), row, 30 * PRICE)
        self.assertEqual(day.events[0]["reason"], "stop_risk")
        self.assertFalse(day.sales)

    def test_internal_terms_and_execution_amounts_must_be_integer_ticks_or_whole_shares(self):
        terms, row, cash = _terms(), _candidate(1), _cash(1)
        for key, value in (("fixed_fee", True), ("fixed_fee", -1), ("cost_bps", .5), ("cost_bps", 1001)):
            invalid = _terms()
            setattr(invalid, key, value)
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                fee(invalid, PRICE, 1, sale=True)
        for changes in ({"volume": 2000.0}, {"volume": True}, {"entry": float(PRICE)}, {"sizing_volume": 0.5}):
            with self.subTest(**changes), self.assertRaises(ValueError):
                _run(terms, row, cash, **changes)
        terms.lots[TICKER] = True
        with self.assertRaises(ValueError):
            _run(terms, row, cash)
