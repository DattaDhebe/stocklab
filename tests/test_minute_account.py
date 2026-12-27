"""One fictional segment and independent checks of cash, capacity and availability."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace as Row

from stock_pick_lab.intraday import _Bar
from stock_pick_lab.minute_account import fee, simulate_day

T = 100_000_000
A, B, C, D = ("XTEST:" + x for x in "ABCD")


def setup(ticker, i=105, score=1, turnover=100, stop=96, target=110):
    return Row(ticker=ticker, signal=i, pattern="momentum", close=100*T, stop=stop*T,
               target=target*T, turnover=turnover*T, score=Fraction(score))


def quote(price=100, low=None, high=None, volume=300_000, opened=1_000_000, closed=2_000_000):
    return Row(bar=_Bar(price*T, (high or price)*T, (low or price)*T, price*T, volume),
               open_us=opened if volume else None, close_us=closed)


def orders(day, kind):
    return [row for row in day.events if row["kind"] == kind]


class MinuteAccountTests(unittest.TestCase):
    def setUp(self):
        self.panel = Row(capital=100000*T, cost_bps=20, fixed_fee=T, lots=dict.fromkeys((A, B, C, D), 1))
        self.signals = {i: [] for i in range(105, 150, 5)}
        self.signals[105] = [setup(A)]
        self.bars = {k: [quote() for _ in range(150)] for k in self.panel.lots}
        self.start = datetime(2025, 1, 8, 8, tzinfo=UTC)
        self.session = Row(date="2025-01-08", start=self.start, signals=self.signals, rows=self.bars)

    def replay(self, **options):
        args = {"ranking": "technical", "stress": 1, "delay": 0, "reserve": 10}
        day = simulate_day(self.panel, self.session, self.panel.capital, **(args | options))
        json.dumps(day.events, allow_nan=False)
        if not day.unresolved:
            self.assertEqual(day.cash, self.panel.capital + sum(s.net for s in day.sales))
        return day

    def test_unresolved_holding_requires_the_last_minute_even_without_a_trigger(self):
        self.bars[A][140] = self.bars[A][145] = quote(volume=1)
        self.bars[A][149] = quote(high=100, closed=86_400_000_000)
        result = self.replay()
        self.assertEqual(result.unresolved, [A])
        self.assertEqual(result.available, self.start + timedelta(days=1, minutes=150))

    def test_integer_invoice_quantity_and_realized_profit(self):
        self.panel.lots[A] = 10
        self.bars[A][111] = quote(high=112)
        for stress in (1, 2):
            result = self.replay(stress=stress)
            sale, = result.sales
            self.assertEqual(sale.cost, (9000 + 9 * stress)*T)
            self.assertEqual(sale.gross, 900*T)
            self.assertEqual(sale.net, 900*T - 199*T*stress//10)
            self.assertEqual(orders(result, "buy")[0]["quantity"], 90)
            self.assertEqual(sale.available, self.start + timedelta(minutes=112, seconds=2))
            self.assertEqual(fee(self.panel, 1, 1, stress=stress, sale=True), stress*(T+1))
        self.panel.cost_bps = 0
        self.panel.fixed_fee = 0
        self.signals[105] = [setup(A, stop=90, target=120)]
        self.assertEqual(orders(self.replay(), "buy")[0]["quantity"], 50)

    def test_stress_can_veto_a_size_and_zero_net_is_exact(self):
        self.panel.cost_bps = 1000
        self.signals[105] = [setup(A, target=130)]
        self.assertTrue(self.replay().sales)
        stressed = self.replay(stress=2)
        self.assertFalse(stressed.sales)
        self.assertEqual(orders(stressed, "candidate")[0]["reason"], "payoff")
        self.panel.cost_bps = 0
        self.panel.fixed_fee = 100*T
        self.bars[A][140] = quote(101)
        sale, = self.replay().sales
        self.assertEqual((sale.gross, sale.net), (100*T, 0))

    def test_shortlist_replacement_means_and_deterministic_order(self):
        self.signals[105] = [setup(D, score=1, turnover=999), setup(C, score=2), setup(B, score=2),
                             setup(A, score=3, target=104)]
        technical = self.replay()
        self.assertEqual(orders(technical, "buy")[0]["ticker"], B)
        self.assertEqual(orders(technical, "candidate")[0]["status"], "size_rejected")
        self.assertEqual(len(orders(technical, "candidate")), 4)
        self.assertEqual(orders(self.replay(ranking="turnover"), "buy")[0]["ticker"], D)
        averages = {(C, "momentum"): 1 + Fraction(1, 10**19), (B, "momentum"): Fraction(1),
                    (D, "momentum"): 0}
        self.assertEqual(orders(self.replay(means=averages), "buy")[0]["ticker"], C)
        self.assertFalse(self.replay(means={}).sales)
        self.signals[105] = [setup(key, score=4-j, target=104 if j < 3 else 110)
                             for j, key in enumerate((A, B, C, D))]
        self.assertFalse(orders(self.replay(), "buy"))

    def test_intervening_information_and_unobserved_sizing_quote_never_replace(self):
        self.signals[105] = [setup(A), setup(B)]
        self.signals[110] = [setup(B, 110)]
        for minute, bar in ((107, quote(low=96)), (109, quote(high=110)), (109, quote(closed=10_000_001)),
                            (110, quote(150, volume=0)), (110, quote(opened=10_000_001)), (110, quote(109))):
            with self.subTest(minute=minute, bar=bar):
                self.bars[A][minute] = bar
                result = self.replay()
                veto, = orders(result, "veto")
                self.assertEqual((veto["status"], veto["ticker"]), ("withheld", A))
                self.assertEqual([b["minute"] for b in orders(result, "buy")], [115])
                self.bars[A][minute] = quote()
        self.bars[A][110] = quote(1, volume=0)
        first = self.replay().events
        self.bars[A][110] = quote(600, volume=0)
        self.assertEqual(first, self.replay().events)

    def test_delayed_rejection_blocks_the_interval_and_sizing_cannot_see_it(self):
        self.signals[110] = [setup(B, 110)]
        self.signals[115] = [setup(C, 115)]
        self.bars[A][110] = quote(opened=10_000_000)
        self.bars[A][111] = quote(volume=1)
        rejected = self.replay(delay=1)
        attempts = orders(rejected, "buy")
        self.assertEqual([(r["minute"], r["status"]) for r in attempts], [(111, "rejected"), (121, "filled")])
        self.assertEqual([r.ticker for r in rejected.sales], [C])
        self.bars[A][111] = quote()
        filled = self.replay(delay=1)
        self.assertEqual(orders(filled, "buy")[0]["quantity"], attempts[0]["quantity"])
        self.assertEqual(orders(filled, "candidate")[:2], orders(rejected, "candidate")[:2])
        self.assertEqual([r.ticker for r in filled.sales], [A])

    def test_both_legs_share_minute_volume_and_stop_retry_keeps_trigger(self):
        self.bars[A][110] = quote(low=94, high=112, volume=130_000)
        self.bars[A][111] = quote(volume=0)
        self.bars[A][112] = quote(price=93)
        result = self.replay()
        sale, = result.sales
        self.assertEqual(sale.gross, -7*99*T)
        events = orders(result, "sell")
        self.assertEqual([v["status"] for v in events], ["rejected", "rejected", "filled"])
        self.assertEqual([v["trigger"] for v in events], ["stop"]*3)
        self.assertEqual(events[0]["capacity"], 31)
        self.assertEqual(events[-1]["price"], 93*T)

    def test_gap_and_realistic_retry_on_a_failed_target(self):
        self.bars[A][111] = quote(112, low=91, volume=1)
        self.bars[A][112] = quote(101)
        result = self.replay()
        self.assertEqual([s["trigger"] for s in orders(result, "sell")], ["target", "target"])
        self.assertEqual(result.sales[0].gross, 99*T)
        self.bars[A][111] = quote(94, high=111)
        self.assertEqual(self.replay().sales[0].gross, -6*99*T)

    def test_strict_retry_opens_after_the_refusal_even_when_recovery_is_worse_or_better(self):
        for trigger, level in (("stop", {"low": 95}), ("target", {"high": 111})):
            for early, later in ((104, 93), (93, 104)):
                for delay in (0, 2_000_000):
                    with self.subTest(trigger=trigger, early=early, delay=delay):
                        self.bars[A][115] = quote(volume=1, closed=delay, **level)
                        self.bars[A][116] = quote(early, opened=59_999_999)
                        self.bars[A][117] = quote(later)
                        legacy = self.replay(delay=1)
                        self.assertEqual(legacy.sales[0].gross, (early - 100)*99*T)
                        self.assertEqual(legacy, self.replay(delay=1, retry_after_receipt=False))
                        result = self.replay(delay=1, retry_after_receipt=True)
                        original, premature, sale = orders(result, "sell")
                        self.assertEqual(premature["reason"], trigger + "_retry_not_yet_known")
                        self.assertEqual(premature["cash"], original["cash"])
                        self.assertEqual((premature["fee"], premature["status"]), (0, "rejected"))
                        self.assertEqual((sale["trigger"], sale["trigger_minute"]), (trigger, 115))
                        self.assertEqual((sale["minute"], sale["retry_open"]), (117, later*T))
                        receipt = self.start + timedelta(minutes=116, microseconds=delay)
                        self.assertEqual(premature["retry_after"], receipt.isoformat())
                        self.assertEqual(sale["retry_after"], receipt.isoformat())
                        self.assertEqual(result.sales[0].gross, (later - 100)*99*T)
                        self.assertEqual(result.sales[0].net, (later - 100)*99*T - 99*T//10 - sale["fee"])

    def test_microsecond_before_retry_is_eligible_and_equal_is_too_late(self):
        for delay, expected in ((59_999_999, 117), (60_000_000, 118), (60_000_001, 118)):
            self.bars[A][115] = quote(low=95, volume=1, closed=delay)
            visits = orders(self.replay(retry_after_receipt=True), "sell")
            self.assertEqual(visits[-1]["minute"], expected)

    def test_first_protective_refusal_survives_new_failures_and_late_observations(self):
        self.signals[115] = [setup(B, 115)]
        self.bars[A][110] = quote(low=94, high=113, volume=130_000)
        self.bars[A][111] = quote(volume=0, closed=30*60_000_000)
        self.bars[A][112] = quote(high=112, volume=1, closed=29*60_000_000)
        self.bars[A][113] = quote(price=103)
        result = self.replay(retry_after_receipt=True)
        visits = orders(result, "sell")
        self.assertEqual([v["reason"] for v in visits], ["participation", "execution_unobserved",
                                                        "participation", None])
        self.assertEqual({(v["quantity"], v["trigger"], v["trigger_minute"]) for v in visits},
                         {(99, "stop", 110)})
        self.assertEqual(visits[-1]["minute"], 113)
        self.assertEqual(orders(result, "candidate")[-1]["reason"], "slot_busy")
        self.assertEqual(result.available, self.start + timedelta(minutes=142))
        self.assertEqual(result.sales[0].available, result.available)

    def test_scheduled_liquidation_retries_only_on_grid_after_first_receipt(self):
        self.bars[A][120] = quote(volume=1, closed=240_000_000)
        self.bars[A][125] = quote(103, closed=86_400_000_000)
        self.bars[A][130] = quote(98)
        result = self.replay(reserve=30, stress=2, retry_after_receipt=True)
        visits = orders(result, "sell")
        self.assertEqual([v["minute"] for v in visits], [120, 125, 130])
        self.assertEqual(visits[1]["reason"], "liquidation_retry_not_yet_known")
        self.assertEqual(visits[-1]["trigger_minute"], 120)
        self.assertEqual(visits[-1]["retry_after"], (self.start + timedelta(minutes=125)).isoformat())
        self.assertEqual(result.sales[0].gross, -2*99*T)
        self.assertEqual(result.available, self.start + timedelta(minutes=126, days=1))

    def test_protection_survives_refused_liquidation_and_both_retry_receipts_apply(self):
        self.bars[A][120] = quote(volume=1, closed=180_000_000)
        self.bars[A][121] = quote(low=95)
        result = self.replay(reserve=30, retry_after_receipt=True)
        self.assertEqual(result.sales[0].gross, -4*99*T)
        self.assertEqual(result.sales[0].available, self.start + timedelta(minutes=124))
        self.bars[A][121] = quote(low=95, volume=1)
        result = self.replay(reserve=30, retry_after_receipt=True)
        visits = orders(result, "sell")
        self.assertEqual((visits[-1]["minute"], visits[-1]["trigger_minute"]), (125, 121))
        self.assertEqual(visits[-1]["retry_after"], (self.start + timedelta(minutes=124)).isoformat())
        self.bars[A][120] = quote(volume=1, high=111)
        self.bars[A][121] = quote(101)
        visits = orders(self.replay(reserve=30, retry_after_receipt=True), "sell")
        self.assertEqual(visits[1]["reason"], "target_retry_not_yet_known")
        self.assertEqual((visits[-1]["minute"], visits[-1]["trigger_minute"]), (122, 120))

    def test_premature_scheduled_retry_cannot_suppress_a_standing_intraminute_stop(self):
        self.bars[A][120] = quote(volume=1, closed=240_000_000)
        self.bars[A][125] = quote(105, low=94, high=111)
        result = self.replay(reserve=30, retry_after_receipt=True)
        visits = orders(result, "sell")
        self.assertEqual(visits[1]["reason"], "liquidation_retry_not_yet_known")
        self.assertEqual((visits[-1]["trigger"], visits[-1]["minute"], visits[-1]["price"]),
                         ("stop", 125, 96*T))
        self.assertIsNone(visits[-1]["retry_after"])
        self.assertEqual(result.sales[0].gross, -4*99*T)

    def test_pending_retry_never_use_premature_open_or_roll_overnight(self):
        for changes in ({"low": 95}, {"high": 112}, {}):
            self.bars[A][140] = quote(volume=1, closed=86_400_000_000, **changes)
            result = self.replay(retry_after_receipt=True)
            self.assertEqual(result.unresolved, [A])
            self.assertFalse(result.sales)
            self.assertEqual(result.cash, self.panel.capital - (9900*T + 99*T//10))
            self.assertEqual(result.available, self.start + timedelta(minutes=141, days=1))
        with self.assertRaises(ValueError):
            self.replay(retry_after_receipt=1)

    def test_liquidation_boundaries_retries_and_unresolved_debit(self):
        self.signals[115] = [setup(B, 115)]
        self.bars[A][120] = quote(volume=1)
        self.bars[A][125] = quote(102)
        early = self.replay(reserve=30)
        self.assertEqual([e["minute"] for e in orders(early, "sell")], [120, 125])
        self.assertEqual(early.sales[0].gross, 2*99*T)
        self.signals[105] = []
        self.assertFalse(orders(self.replay(reserve=30), "buy"))
        self.signals[105] = [setup(A)]
        for i in range(140, 150):
            self.bars[A][i] = quote(volume=0)
        result = self.replay()
        self.assertEqual(result.unresolved, [A])
        self.assertFalse(result.sales)
        self.assertEqual([e["minute"] for e in orders(result, "sell")], [140, 145])
        self.assertEqual(result.cash, self.panel.capital - (9900*T + 99*T//10))

    def test_receipt_aware_cash_reuse(self):
        self.signals.update({i: [setup(B, i)] for i in (115, 120, 125, 130)})
        for i in (111, 126, 136):
            self.bars[A if i == 111 else B][i] = quote(high=110)
        self.bars[A][110] = quote(closed=9*60_000_000)
        result = self.replay()
        self.assertEqual(result.sales[0].available, self.start + timedelta(minutes=120))
        self.assertEqual([o["minute"] for o in orders(result, "buy")], [110, 125, 135])
        self.assertEqual(len(result.sales), 3)

    def test_fourth_setup_cannot_enter_after_three_round_trips(self):
        for rows in self.bars.values():
            rows.extend(quote() for _ in range(10))
        for i in (105, 115, 125, 135):
            self.signals[i] = [setup(A, i)]
            self.bars[A][i+6] = quote(high=111)
        result = self.replay()
        self.assertEqual(len(result.sales), 3)
        self.assertEqual(orders(result, "candidate")[-1]["reason"], "daily_limit")

    def test_optional_cost_gate_receives_only_the_known_sizing_price(self):
        self.signals[105].append(setup(B))
        seen = []

        def cost(ticker, minute, price, quantity):
            seen.append((ticker, minute, price, quantity))
            return {"reason": "cost_veto", "observations": 3}

        self.bars[A][111] = quote(price=300)
        result = self.replay(delay=1, veto=cost)
        self.assertEqual(seen, [(A, 111, 100*T, 99)])
        self.assertFalse(orders(result, "buy"))
        self.assertEqual(orders(result, "veto")[0]["cost_test"], {"reason": "cost_veto", "observations": 3})
        with self.assertRaises(ValueError):
            self.replay(veto=lambda *_: {})

    def test_latest_account_receipt_includes_rejections_after_this_date(self):
        self.assertIsNone(self.replay(means={}).available)
        self.bars[A][110] = quote(volume=5, closed=86_400_000_000)
        rejected = self.replay()
        self.assertFalse(rejected.sales)
        self.assertEqual(rejected.available, self.start + timedelta(days=1, minutes=111))
        self.bars[A][110] = quote()
        self.bars[A][140] = quote(volume=1, closed=86_400_000_000)
        sold = self.replay()
        self.assertEqual(sold.available, self.start + timedelta(days=1, minutes=141))
        self.assertEqual(sold.sales[0].available, sold.available)
        self.bars[A][145] = quote(volume=1)
        halted = self.replay()
        self.assertEqual(halted.unresolved, [A])
        self.assertEqual(halted.available, sold.available)

    def test_large_rational_means_sort_exactly_without_large_display_values(self):
        self.signals[105].append(setup(B))
        result = self.replay(means={(A, "momentum"): Fraction(1),
                                    (B, "momentum"): 1 + Fraction(1, 10**5000)})
        winner = orders(result, "candidate")[0]
        self.assertEqual((winner["ticker"], winner["mean"]), (B, 1.0))

    def test_invalid_parameters_or_duplicate_candidates(self):
        for settings in ({"stress": True}, {"reserve": 15}, {"ranking": "best"}, {"delay": 5},
                         {"means": {(A, "momentum"): float("nan")}}):
            with self.assertRaises(ValueError):
                self.replay(**settings)
        self.signals[105].append(setup(A))
        with self.assertRaises(ValueError):
            self.replay()
