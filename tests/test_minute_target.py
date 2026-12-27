"""Fictional target gaps, refusal clocks and prior-window diagnostics."""

import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.intraday import _Bar
from stock_pick_lab.minute_account import simulate_day
from stock_pick_lab.minute_panel import Candidate, Minute, Session, demo_panel
from stock_pick_lab.minute_replay import POLICIES, _pair, replay_intraday

T = 100_000_000
NAME = "XTEST:ABC"
TARGET = 110 * T
START = datetime(2025, 1, 6, 8, tzinfo=UTC)


def _print(price=100 * T, *, high=None, low=None, volume=300_000):
    bar = _Bar(price, high or price, low or price, price, volume)
    return Minute(bar, 1_000_000 if volume else None, 2_000_000)


def _panel(changes, train=0):
    signal = Candidate(NAME, 105, "breakout", 100 * T, 96 * T, TARGET, 100_000 * T, Fraction(1))
    bars = tuple(changes.get(i, _print()) for i in range(150))
    sessions = []
    for index in range(train + 1):
        start = START + timedelta(days=index)
        sessions.append(Session(str(start.date()), start, start + timedelta(minutes=150),
                                {NAME: bars}, {105: [signal]}, {}))
    return SimpleNamespace(capital=100_000 * T, cost_bps=20, fixed_fee=T, timezone="UTC",
                           lots={NAME: 10}, sessions=sessions, coverage={"training_sessions": train})


def _trial(changes, *, strict=False, stress=1):
    panel = _panel(changes)
    day = simulate_day(panel, panel.sessions[0], panel.capital, ranking="technical", stress=stress,
                       delay=1, reserve=30, retry_after_receipt=strict)
    return day, [e for e in day.events if e["kind"] == "sell"]


class MinuteTargetTests(unittest.TestCase):
    def test_retry_prices_both_legs_and_fees_from_the_original_plan(self):
        for strict in (False, True):
            for stress in (1, 2):
                with self.subTest(strict=strict, stress=stress):
                    day, attempts = _trial({114: _print(118 * T, volume=89_999),
                                            115: _print(125 * T), 116: _print(133 * T)},
                                           strict=strict, stress=stress)
                    sale, = day.sales
                    self.assertEqual(sale.gross, 900 * T)
                    self.assertEqual(sale.net, 900 * T - 199 * T * stress // 10)
                    self.assertEqual(day.cash, 100_000 * T + sale.net)
                    first, last = attempts[0], attempts[-1]
                    self.assertEqual((first["capacity"], first["reason"]), (89, "participation"))
                    self.assertEqual([a["price"] for a in attempts], [TARGET] * len(attempts))
                    self.assertEqual([a["observed_price"] for a in attempts],
                                     ([118 * T, 125 * T, 133 * T] if strict else [118 * T, 125 * T]))
                    self.assertEqual((last["trigger"], last["trigger_minute"]), ("target", 114))
                    self.assertEqual(last["fee"], 109 * T * stress // 10)
                    if strict:
                        early = attempts[1]
                        self.assertEqual(early["reason"], "target_retry_not_yet_known")
                        self.assertEqual((early["cash"], early["fee"]), (first["cash"], 0))
                        self.assertEqual(last["retry_open"], 133 * T)

    def test_opening_and_intraminute_touches_preserve_original_observation(self):
        for price, high, source in ((TARGET, TARGET, "open"), (TARGET + 1, 122 * T, "open"),
                                    (100 * T, 122 * T, "high")):
            with self.subTest(price=price):
                day, attempts = _trial({113: _print(TARGET - 1), 114: _print(price, high=high)})
                attempt, = attempts
                self.assertEqual((attempt["minute"], attempt["trigger"], attempt["price"]), (114, "target", TARGET))
                self.assertEqual(attempt["observed_price"], price if source == "open" else high)
                self.assertEqual((attempt["price_source"], attempt["target"]), (source, TARGET))
                self.assertEqual(day.sales[0].gross, 900 * T)

    def test_worse_openings_missing_prints_and_other_exit_triggers(self):
        day, attempts = _trial({114: _print(high=TARGET, volume=1), 115: _print(150 * T, volume=0),
                                116: _print(94 * T)})
        self.assertEqual((attempts[1]["price"], attempts[1]["reason"]), (None, "execution_unobserved"))
        self.assertIsNone(attempts[1]["observed_price"])
        self.assertEqual((attempts[-1]["trigger"], day.sales[0].gross), ("target", -540 * T))
        day, attempts = _trial({114: _print(low=94 * T, high=120 * T)})
        self.assertEqual((attempts[0]["trigger"], day.sales[0].gross), ("stop", -360 * T))
        day, attempts = _trial({120: _print(99 * T, high=120 * T)})
        self.assertEqual((attempts[0]["trigger"], day.sales[0].gross), ("liquidation", -90 * T))
        day, attempts = _trial({i: _print(150 * T, volume=1) for i in range(114, 150)})
        self.assertEqual((day.unresolved, day.sales), ([NAME], []))
        self.assertTrue(all(a["fee"] == 0 and a["cash"] == attempts[0]["cash"] for a in attempts))

    def test_rankings_training_and_sizing_diagnostics_share_the_sale_ceiling(self):
        def sample(opening):
            return _panel({114: _print(high=TARGET, volume=1), 115: _print(opening)}, train=40)

        exact, gap = sample(TARGET), sample(125 * T)
        for policy in POLICIES:
            with self.subTest(policy=policy):
                settings = {"policy": policy, "stress": 1, "ranking": "turnover"}
                control, learned = _pair(exact, settings, 0)
                fixed, variant = _pair(gap, settings, 5)
                self.assertEqual((fixed["completed"], variant["completed"]), (1, 1))
                self.assertEqual(fixed["net_on_sales"], control["net_on_sales"])
                self.assertEqual(learned["last_fold"], variant["last_fold"])
                self.assertEqual(learned["closing_cash"], variant["closing_cash"])
                self.assertNotEqual(fixed["decision_digest"], control["decision_digest"])
                if policy in ("cost", "coverage"):
                    estimate = next(e for e in fixed["last_events"] if e["kind"] == "buy")["cost_test"]
                    self.assertEqual(estimate["mean_high_factor"], 1.25)
                    self.assertEqual(estimate["estimated_net"], control["net_on_sales"])
                    self.assertEqual(estimate["estimated_sale"], TARGET)

    def test_saved_report_binds_the_cap_and_opening_even_for_the_same_cash(self):
        data = demo_panel("japan")
        bars = data["sessions"][240]["observations"][data["listings"][0]["ticker"]]
        bars[116][4] = 1
        bars[117][:4] = [120] * 4
        result = replay_intraday(data, detail_limit=100)
        account = result["accounts"][0]
        sell = next(e for e in account["last_events"] if e["kind"] == "sell" and e["status"] == "filled")
        self.assertEqual((result["target_cap_version"], sell["price"], sell["observed_price"]),
                         (1, TARGET, 120 * T))
        bars[117][:4] = [121] * 4
        changed = replay_intraday(data, detail_limit=0)
        self.assertEqual(account["closing_cash"], changed["accounts"][0]["closing_cash"])
        self.assertNotEqual(account["decision_digest"], changed["accounts"][0]["decision_digest"])
        changed["target_cap_version"] = True
        with self.assertRaisesRegex(ValueError, "differs"):
            replay_intraday(data, detail_limit=0, record=changed)
