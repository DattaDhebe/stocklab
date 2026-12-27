"""Synthetic, dated auctions with an independently known answer."""

import json
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.archive import review_archive
from stock_pick_lab.data import Bar
from stock_pick_lab.demo import DEMO_MARKETS, _generate
from stock_pick_lab.economics import (
    _Portfolio,
    _terms,
    capture_choices,
    compare_strategies,
    evaluate_choices,
    paper_plan,
)
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import capture
from tests.test_evidence import fixture


class Tape:
    exchange = "XNAS"
    lookback = 200
    benchmark = "INDEX:M"
    lot_size = 1
    unit_scale = 1
    cost_bps = 20

    def __init__(self, n=5, names=("A",)):
        self.sessions = tuple(date(2024, 1, 1) + timedelta(days=i)
                              for i in range(self.lookback + n))
        self.as_of = self.sessions[-1]
        self.rows = []
        self.actions = []
        self.series = {}
        for name in (*names, "M"):
            venue = "INDEX" if name == "M" else self.exchange
            key = f"{venue}:{name}"
            self.series[key] = {d: Bar(d, venue, name, 100, 102, 99, 100, 20000)
                                for d in self.sessions}
            if venue != "INDEX":
                self.rows.append({"ticker": key, "close": 100, "stop": 96, "target": 108,
                                  "issuer": name, "status": "WATCH", "features": {"sma_200": 98}})

    def actions_between(self, ticker, start, end):
        return [a for a in self.actions if start < a["ex_date"] <= end]

    def edit(self, offset, key="XNAS:A", **fields):
        day = self.sessions[self.lookback + offset - 1]
        self.series[key][day] = replace(self.series[key][day], **fields)

    def candidates(self, index):
        return self.rows

    def analyze(self, ticker):
        return next(r for r in self.rows if r["ticker"] == ticker)

    def context(self):
        return {"data_kind": "synthetic_or_mixed"}

    def capture(self, **kwargs):
        return capture_choices(self, index=self.lookback - 1, **kwargs)

    def outcome(self, **kwargs):
        return evaluate_choices(self, self.capture(**kwargs))["outcomes"][0]


class FillTest(unittest.TestCase):
    def test_sale_direction_compares_split_adjusted_proceeds_without_dividends_or_charges(self):
        tape = Tape()
        tape.actions = [{"kind": "split", "ex_date": tape.sessions[-4], "factor": 2,
                         "known_before_open": True}]
        for offset in range(2, 6):
            tape.edit(offset, open=50, low=49, high=51, close=50.1)
        sale = tape.outcome()
        self.assertLess(sale["exit"], sale["entry"])
        self.assertTrue(sale["sale_above_entry"])
        self.assertGreater(sale["gross_pnl"], 0)
        self.assertLess(sale["net_pct"], 0)
        tape.actions = [{"kind": "dividend", "ex_date": tape.sessions[-4], "amount": 2,
                         "pay_date": tape.sessions[-2], "settled": True, "known_before_open": True}]
        for offset in range(2, 6):
            tape.edit(offset, open=98, low=97, high=101, close=99)
        dividend = tape.outcome()
        self.assertFalse(dividend["sale_above_entry"])
        self.assertGreater(dividend["net_pct"], 0)
        self.assertGreater(dividend["gross_pnl"], 0)

    def test_prior_entry_limit_and_same_session_sale_capacity_are_separate(self):
        for lot in (1, 10, 100):
            with self.subTest(lot=lot):
                tape = Tape()
                tape.lot_size = lot
                tape.edit(0, volume=lot * 100 - 1)
                plan = tape.capture(capital=300000)["choices"][0]
                self.assertEqual(plan["prior_volume_cap"], 0)
                missed = tape.outcome(capital=300000)
                self.assertEqual(missed["entry_blocker"], "prior_volume")
                self.assertEqual(missed["status"], "unfilled")
                tape.edit(0, volume=lot * 100)
                tape.edit(1, volume=lot * 200 - 1, low=94)
                blocked = tape.outcome(capital=300000)
                self.assertEqual(blocked["exit_capacity"]["earlier_shares"], lot)
                self.assertEqual(blocked["exit_capacity"]["available_shares"], lot - 1)
                self.assertEqual(blocked["exit_capacity"]["blocked_by"], "volume")
                self.assertIsNone(blocked["net_pct"])
                tape.edit(1, volume=lot * 200, low=94)
                filled = tape.outcome(capital=300000)
                self.assertEqual(filled["reason"], "stop")
                self.assertIsNone(filled["exit_capacity"]["blocked_by"])

    def test_a_thin_intervening_day_cannot_override_the_actual_sale_capacity(self):
        tape = Tape()
        tape.edit(0, volume=500)
        tape.edit(2, volume=1)
        tape.edit(3, low=90, volume=500)
        exit_info = tape.outcome()["exit_capacity"]
        self.assertEqual(exit_info["required_shares"], 5)
        self.assertEqual(exit_info["earlier_shares"], 0)
        self.assertIsNone(exit_info["blocked_by"])
        tape.edit(3, volume=499)
        blocked = tape.outcome()
        self.assertEqual(blocked["status"], "unresolved")
        self.assertEqual(blocked["exit_capacity"]["blocked_by"], "volume")
        self.assertIsNone(blocked["net_pct"])

    def test_opening_proxy_is_invariant_to_full_session_volume_range_and_limits(self):
        tape = Tape()
        tape.edit(0, volume=1550)
        original = tape.capture()
        proxy = {"eligible": True, "quantity": 15, "receipt_verified": False}
        for volume, high, low, limited, blocker, reason, quantity in [
            (20000, 102, 99, False, None, "time", 15),
            (1499, 102, 99, False, "capacity", "entry_capacity", 0),
            (0, 102, 99, False, "locked", "entry_locked_or_limited", 15),
            (20000, 100, 100, False, "locked", "entry_locked_or_limited", 15),
            (20000, 102, 99, True, "price_limit", "entry_locked_or_limited", 15),
            (1500, 102, 90, False, None, "exit_capacity_or_limit", 15),
        ]:
            with self.subTest(reason=reason, blocker=blocker, volume=volume):
                tape.edit(1, volume=volume, high=high, low=low)
                tape.price_limits = {"XNAS:A": {tape.sessions[-5]: (90, 100)}} if limited else {}
                result = evaluate_choices(tape, original)
                fill = result["outcomes"][0]
                self.assertEqual(fill["opening_proxy"], proxy)
                self.assertEqual(fill["entry_blocker"], blocker)
                self.assertEqual((fill["reason"], fill["quantity"]), (reason, quantity))
                counts = result["summary"]["opening_proxy"]
                self.assertEqual(counts["passed"], 1)
                self.assertEqual(counts["blocked"], int(blocker is not None))
                self.assertEqual(counts["entered"], int(blocker is None))

    def test_opening_proxy_distinguishes_missing_prices_rejections_and_later_gaps(self):
        tape = Tape()
        del tape.series["XNAS:A"][tape.sessions[-5]]
        self.assertEqual(tape.outcome()["opening_proxy"],
                         {"eligible": None, "quantity": None, "receipt_verified": False})
        report = compare_strategies(tape)["normal"]["top_1"]["opening_proxy"]
        self.assertEqual(report["not_assessed"], 1)
        self.assertIsNone(report["blocked_pct_of_passed"])
        tape = Tape()
        del tape.series["XNAS:A"][tape.sessions[-4]]
        self.assertTrue(tape.outcome()["opening_proxy"]["eligible"])
        for opening, reason in [(101, "open_gap"), (100.46, "slipped_gap")]:
            # Only the open should be read before a price rejection.
            tape.series["XNAS:A"][tape.sessions[-5]] = type(
                "Opening", (), {"open": opening, "date": tape.sessions[-5], "key": "XNAS:A"})()
            fill = tape.outcome()
            self.assertEqual(fill["reason"], reason)
            self.assertEqual(fill["opening_proxy"],
                             {"eligible": False, "quantity": 0, "receipt_verified": False})
        tape = Tape()
        tape.edit(0, volume=99)
        self.assertFalse(tape.outcome()["opening_proxy"]["eligible"])
        tape = Tape()
        tape.rows[0]["stop"] = 90
        self.assertFalse(tape.outcome()["opening_proxy"]["eligible"])

    def test_opening_proxy_counts_only_entry_blocks_in_all_scenarios(self):
        tape = Tape(30)
        tape.edit(6, volume=1)
        tape.edit(11, high=100, low=100)
        tape.price_limits = {"XNAS:A": {tape.sessions[tape.lookback + 15]: (100, 110)}}
        tape.edit(21, open=101)
        del tape.series["XNAS:A"][tape.sessions[-5]]
        results = compare_strategies(tape)
        for name in ("normal", "doubled"):
            for group in ("top_1", "random_3", "eligible_pool"):
                self.assertEqual(results[name][group]["opening_proxy"], {
                    "passed": 4, "rejected": 1, "not_assessed": 1, "entered": 1,
                    "blocked": 3, "blocked_pct_of_passed": 75, "receipt_verified": False,
                    "blockers": {"capacity": 1, "locked": 1, "price_limit": 1},
                })
            # Unknown exposure in window three stops later funded entries.
            shared = results[name]["shared_cash"]["opening_proxy"]
            self.assertEqual((shared["passed"], shared["not_assessed"]), (3, 3))

    @staticmethod
    def charged(tape):
        tape.cost_bps = 0
        tape.charges = {
            "version": 1,
            "buy": [{"name": "fee", "fixed": 100, "increment": 1}],
            "sell": [{"name": "fee", "fixed": 20, "increment": 1}],
        }
        return tape

    def test_per_fill_charges_in_budget_stop_risk_benchmark_and_both_scenarios(self):
        tape = self.charged(Tape())
        plan = paper_plan(tape, "XNAS:A")
        # At most 500 of stop risk. The two fees consume 120 of that allowance.
        self.assertEqual(plan["quantity"], 83)
        self.assertAlmostEqual(plan["reserved"], 83 * 100.5 + 100)
        self.assertAlmostEqual(plan["planned_stop_loss"], 83 * (100.5 - 95.952) + 120)
        fill = tape.outcome()
        self.assertEqual(fill["quantity"], 98)
        self.assertEqual(fill["buy_charges"], {"lines": {"fee": 100}, "total": 100})
        self.assertEqual(fill["sell_charges"], {"lines": {"fee": 20}, "total": 20})
        comparison = compare_strategies(tape)
        for name, factor in (("normal", 1), ("doubled", 2)):
            scenario = comparison[name]
            self.assertEqual(scenario["charges"], tape.charges)
            self.assertEqual(scenario["charge_multiplier"], factor)
            buy, sell = 100 * factor, 20 * factor
            entry, exit_price = 100 + .05 * factor, 100 - .05 * factor
            qty = int((10000 - buy) / entry)
            net = (qty * exit_price - sell) / (qty * entry + buy) - 1
            index = (10000 * exit_price / entry - sell) / (10000 + buy) - 1
            self.assertAlmostEqual(scenario["top_1"]["mean_trade_net_pct"], 100 * net, 5)
            self.assertAlmostEqual(scenario["eligible_pool"]["mean_trade_net_pct"], 100 * net, 5)
            self.assertAlmostEqual(scenario["benchmark"]["total_return_pct"], 100 * index, 5)
            funded = int((500 - buy - sell) / (100.5 - 96 * (1 - .0005 * factor)))
            self.assertAlmostEqual(scenario["shared_cash"]["ending_cash"],
                                   100000 + funded * (exit_price - entry) - buy - sell)

    def test_fee_dependent_tax_and_rounding_on_actual_scaled_stop_not_signal(self):
        tape = self.charged(Tape())
        tape.unit_scale = .01
        tape.lot_size = 10
        tape.charges["sell"] = [
            {"name": "fee", "bps": 100, "increment": .05},
            {"name": "tax", "on": ["fee"], "bps": 1000, "increment": .01},
        ]
        tape.edit(1, low=90, volume=40000)
        # 200 shares at 95.952 quote units. A local fee of 1.91904 rounds to 1.90.
        fill = tape.outcome()
        self.assertEqual(fill["reason"], "stop")
        self.assertEqual(fill["quantity"], 200)
        self.assertEqual(fill["sell_charges"], {"lines": {"fee": 1.90, "tax": .19}, "total": 2.09})
        self.assertAlmostEqual(fill["net_pct"], 100 * ((191.904 - 2.09) / 300.1 - 1), 5)

    def test_rounded_fee_and_tax_cutoff_is_inclusive_for_a_complete_lot(self):
        tape = self.charged(Tape())
        tape.lot_size = 10
        tape.charges["buy"] = [
            {"name": "fee", "fixed": 50, "bps": 50, "maximum": 100, "increment": .05},
            {"name": "tax", "bps": 2000, "on": ["fee"], "increment": .01},
        ]
        # 90 * 100.05 + 95.00 + 19.00 uses exactly the available 9,118.50.
        self.assertEqual(tape.capture(capital=91185)["choices"][0]["quantity"], 80)
        fill = tape.outcome(capital=91185)
        self.assertEqual(fill["quantity"], 90)
        self.assertEqual(fill["buy_charges"]["total"], 114)
        self.assertEqual(tape.outcome(capital=91184.9)["quantity"], 80)

    def test_itemized_costs_require_one_source_and_unchanged_assumptions(self):
        tape = self.charged(Tape())
        frozen = tape.capture()
        tape.charges["sell"][0]["name"] = "changed"
        self.assertEqual(frozen["charges"]["sell"][0]["name"], "fee")
        with self.assertRaises(ValueError):
            evaluate_choices(tape, frozen)
        with self.assertRaises(ValueError):
            tape.capture(cost_bps=1)
        for key in ("cost_bps", "buy_tax_bps", "sell_tax_bps"):
            tape = self.charged(Tape())
            setattr(tape, key, 1)
            with self.subTest(key=key), self.assertRaises(ValueError):
                tape.capture(cost_bps=0)

        class Changed(Tape):
            def actions_between(self, *args):
                self.charges["buy"][0]["fixed"] += 1
                return []

        with self.assertRaisesRegex(ValueError, "changed"):
            self.charged(Changed()).outcome()

    def test_fee_larger_than_sale_value_withholds_path_and_benchmark(self):
        tape = self.charged(Tape())
        tape.charges["sell"][0]["fixed"] = 20000
        self.assertEqual(paper_plan(tape, "XNAS:A")["reason"], "size_below_lot")
        self.assertEqual(tape.outcome()["status"], "unresolved")
        report = compare_strategies(tape)["normal"]
        self.assertIsNone(report["benchmark"]["total_return_pct"])
        self.assertIsNone(report["top_1"]["total_return_pct"])

    def test_changed_cost_and_lot_during_review_cannot_produce_a_plan_or_label(self):
        class ChangedPlan(Tape):
            def analyze(self, ticker):
                self.cost_bps += 10
                return super().analyze(ticker)

        class ChangedScreen(Tape):
            def candidates(self, index):
                self.lot_size = 50
                return super().candidates(index)

        class ChangedActions(Tape):
            def actions_between(self, ticker, start, end):
                self.sell_tax_bps = 25
                return []

        with self.assertRaisesRegex(ValueError, "changed"):
            paper_plan(ChangedPlan(), "XNAS:A")
        with self.assertRaisesRegex(ValueError, "changed"):
            ChangedScreen().capture()
        with self.assertRaisesRegex(ValueError, "changed"):
            ChangedActions().outcome()
        with self.assertRaisesRegex(ValueError, "changed"):
            compare_strategies(ChangedActions())

    def test_invalid_adapter_sizing_cannot_create_an_affordable_lot(self):
        for field, value in (("unit_scale", 0), ("unit_scale", float("nan")),
                             ("lot_size", False), ("lot_size", 1.5)):
            tape = Tape()
            setattr(tape, field, value)
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                tape.capture()
        tape = Tape()
        tape.rows[0]["lot_size"] = True
        with self.assertRaises(ValueError):
            tape.capture()

    def test_side_specific_taxes_affect_sizing_risk_and_benchmark_once(self):
        tape = Tape()
        tape.buy_tax_bps = 100
        tape.sell_tax_bps = 200
        close, stop = 100, 96
        plan = paper_plan(tape, "XNAS:A")
        risk = close * 1.005 * 1.011 - stop * .9995 * .979
        quantity = int(500 / risk)
        self.assertEqual(plan["quantity"], quantity)
        self.assertEqual(plan["buy_tax_bps"], 100)
        self.assertAlmostEqual(plan["planned_stop_loss"], quantity * risk)
        self.assertAlmostEqual(plan["reserved"], quantity * close * 1.005 * 1.011)
        self.assertEqual(tape.outcome()["quantity"], 98)
        report = compare_strategies(tape)
        for name, factor in (("normal", 1), ("doubled", 2)):
            data = report[name]
            self.assertEqual(data["buy_tax_bps"], 100 * factor)
            self.assertEqual(data["sell_tax_bps"], 200 * factor)
            opening = close * (1 + factor * .0005) * (1 + factor * .011)
            proceeds = close * (1 - factor * .0005) * (1 - factor * .021)
            net = 100 * (proceeds / opening - 1)
            self.assertAlmostEqual(data["top_1"]["mean_trade_net_pct"], net, 5)
            self.assertAlmostEqual(data["benchmark"]["total_return_pct"], net, 5)
            if factor == 1:
                self.assertAlmostEqual(data["shared_cash"]["ending_cash"],
                                       100000 + quantity * (proceeds - opening))
        # A fee override retains the local taxes.
        self.assertAlmostEqual(tape.outcome(cost_bps=0)["net_pct"],
                               100 * (99.95 * .98 / (100.05 * 1.01) - 1), 5)

    def test_tax_bounds_and_changed_assumptions(self):
        tape = Tape()
        original = tape.capture()
        tape.sell_tax_bps = 1
        with self.assertRaises(ValueError):
            evaluate_choices(tape, original)
        for key in ("buy_tax_bps", "sell_tax_bps"):
            for value in (True, -1, 1001, float("inf"), float("nan"), None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    tape = Tape()
                    setattr(tape, key, value)
                    tape.outcome()

    def test_freeze_before_open_then_time_exit_even_if_high_crosses_target(self):
        tape = Tape()
        tape.edit(0, volume=550)
        capture = tape.capture()
        self.assertEqual(capture["choices"][0]["quantity"], 5)
        tape.edit(1, high=130)
        tape.edit(5, high=105, close=103)
        self.assertEqual(capture, tape.capture())
        fill = evaluate_choices(tape, json.loads(json.dumps(capture)))["outcomes"][0]
        self.assertEqual(fill["reason"], "time")
        self.assertEqual(fill["quantity"], 5)
        self.assertEqual(fill["entry"], 100.05)
        self.assertEqual(fill["exit"], 102.9485)
        self.assertAlmostEqual(fill["net_pct"], 100 * (102.9485 * .999 / (100.05 * 1.001) - 1), 5)

    def test_raw_and_slipped_open_gates_are_independent(self):
        for opening, reason in [(100.51, "open_gap"), (100.46, "slipped_gap"),
                                (99.49, "open_gap"), (99.5, "time")]:
            with self.subTest(opening=opening):
                tape = Tape()
                tape.edit(1, open=opening)
                self.assertEqual(tape.outcome()["reason"], reason)
        tape.rows[0]["stop"] = 90
        tape.edit(1, open=100)
        self.assertEqual(tape.outcome()["reason"], "entry_risk")
        tape.rows[0]["stop"] = 99.5
        tape.edit(1, open=99.5)
        self.assertEqual(tape.outcome()["status"], "unfilled")

    def test_future_volume_disproves_quantity_and_same_day_stop_uses_both_sides(self):
        tape = Tape()
        tape.edit(0, volume=1_000)
        tape.edit(1, volume=999)
        self.assertEqual(tape.outcome()["status"], "unfilled")
        tape.edit(1, volume=1_999, low=90, high=140)
        self.assertEqual(tape.outcome()["status"], "unresolved")
        tape.edit(1, volume=2_000)
        self.assertEqual(tape.outcome()["reason"], "stop")
        self.assertEqual(tape.outcome()["exit"], 95.952)

    def test_adverse_gap_and_locked_or_limited_exit(self):
        tape = Tape()
        tape.edit(2, open=85, low=85)
        self.assertEqual(tape.outcome()["exit"], 84.9575)
        tape.price_limits = {"XNAS:A": {tape.sessions[-4]: (85, 105)}}
        self.assertEqual(tape.outcome()["status"], "unresolved")
        tape.price_limits = {}
        tape.edit(2, high=85, close=85)
        self.assertEqual(tape.outcome()["status"], "unresolved")

    def test_adjusted_stop_and_settlement(self):
        tape = Tape()
        tape.actions = [{"kind": "split", "factor": 2, "ex_date": tape.sessions[-4],
                         "known_before_open": True}]
        for day in range(2, 6):
            tape.edit(day, open=50, close=50, low=49, high=51)
        self.assertAlmostEqual(tape.outcome()["net_pct"], -.29955, 4)
        tape.actions[0]["known_before_open"] = False
        self.assertEqual(tape.outcome()["status"], "unresolved")
        tape.actions[0].update(kind="dividend", amount=50, known_before_open=True, settled=False)
        self.assertIsNone(tape.outcome()["net_pct"])
        tape.actions[0].update(settled=True, pay_date=tape.sessions[-1])
        self.assertAlmostEqual(tape.outcome()["net_pct"],
                               100 * ((49.975 * .999 + 50) / (100.05 * 1.001) - 1), 5)
        tape.actions[0].update(ex_date=tape.sessions[-5], settled=False, amount=2)
        for day in range(1, 6):
            tape.edit(day, open=98, close=98, low=97, high=99)
        self.assertAlmostEqual(tape.outcome()["net_pct"], -.29955, 4)
        self.assertEqual(compare_strategies(tape)["normal"]["shared_cash"]["unresolved"], 1)

    def test_next_open_sizing_uses_frozen_budget_and_translated_prior_volume(self):
        tape = Tape()
        tape.edit(1, open=99.5)
        self.assertEqual(tape.capture()["choices"][0]["quantity"], 99)
        self.assertEqual(tape.outcome()["quantity"], 100)
        shared = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertAlmostEqual(shared["ending_cash"], 100000 + 99 * (99.95 * .999 - 99.54975 * 1.001))
        tape.actions = [{"kind": "split", "ex_date": tape.sessions[-5], "factor": 2,
                         "known_before_open": True}]
        tape.edit(0, volume=750)
        for day in range(1, 6):
            tape.edit(day, open=50, close=50, low=49, high=51)
        self.assertEqual(tape.outcome()["quantity"], 15)
        self.assertEqual(tape.outcome()["status"], "completed")
        tape.actions[0]["known_before_open"] = False
        self.assertEqual(tape.outcome()["status"], "unresolved")

    def test_missing_sessions_after_stop_or_declined_open_do_not_change_outcome(self):
        tape = Tape()
        tape.edit(1, low=95)
        del tape.series["XNAS:A"][tape.sessions[-1]]
        self.assertEqual(tape.outcome()["reason"], "stop")
        tape.edit(1, open=101)
        self.assertEqual(tape.outcome()["reason"], "open_gap")
        tape.edit(1, open=100, low=99)
        self.assertEqual(tape.outcome()["reason"], "missing_session")

    def test_later_action_after_exit_does_not_rewrite_result(self):
        tape = Tape()
        tape.edit(1, low=95)
        tape.actions = [{"kind": "split", "ex_date": tape.sessions[-2],
                         "known_before_open": False}]
        self.assertEqual(tape.outcome()["reason"], "stop")

    def test_pending_until_five_sessions_and_stale_signal(self):
        tape = Tape(4)
        tape.edit(1, low=90)
        result = evaluate_choices(tape, tape.capture())
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["sessions_needed"], 1)
        tape.as_of += timedelta(days=1)
        self.assertEqual(paper_plan(tape, "XNAS:A")["status"], "NO_TRADE")

    def test_capture_validation_and_no_substitution(self):
        tape = Tape(names=("A", "B"))
        choice = tape.capture(limit=1)
        tape.edit(1, open=101)
        only, = evaluate_choices(tape, choice)["outcomes"]
        self.assertEqual(only["ticker"], "XNAS:A")
        self.assertEqual(only["status"], "unfilled")
        self.assertIsNone(only["net_pct"])
        choice["choices"][0]["ticker"] = "XNAS:B"
        with self.assertRaises(ValueError):
            evaluate_choices(tape, choice)

    def test_reverse_split_whole_lots_and_fractional_entitlement(self):
        tape = Tape()
        tape.actions = [{"kind": "split", "factor": 1 / 3, "numerator": 1, "denominator": 3,
                         "ex_date": tape.sessions[-4], "known_before_open": True}]
        for day in range(2, 6):
            tape.edit(day, open=300, close=300, low=299, high=301)
        tape.edit(0, volume=900)
        self.assertAlmostEqual(tape.outcome()["net_pct"], -.29955, 4)
        tape.edit(0, volume=800)
        self.assertEqual(tape.outcome()["reason"], "unsupported_split")

    def test_lot_quote_units_and_unsupported_costs(self):
        tape = Tape()
        tape.lot_size = 100
        self.assertEqual(tape.capture()["choices"][0]["quantity"], 0)
        tape.unit_scale = .01
        self.assertEqual(tape.capture()["choices"][0]["quantity"], 200)
        tape.cost_bps = None
        self.assertEqual(tape.outcome()["reason"], "costs_unknown")
        self.assertEqual(tape.outcome(cost_bps=12)["status"], "completed")

    def test_extreme_quote_unit_still_bounds_opening_position(self):
        tape = Tape()
        tape.unit_scale = 1e-9
        tape.rows[0].update(close=2e-8, stop=1.9e-8)
        for i in range(6):
            tape.edit(i, open=2e-8, high=3e-8, low=1.95e-8, close=2e-8, volume=10**15)
        self.assertEqual(tape.outcome(capital=1e15)["quantity"], 2**31 - 1)


class NoticeTest(unittest.TestCase):
    @staticmethod
    def step(tape, notices=None, *, multiple=1, halt=None):
        book = _Portfolio(100000)
        book.block = halt
        i = tape.lookback - 1
        terms = _terms(tape, None, 100000, multiple)
        fills = book.step(tape, i, tape.sessions[i + 1:i + 6], tape.rows[:3],
                          terms, tape.series, None, notices=notices)
        return book, fills

    def test_signal_notice_applies_only_to_the_named_issuer_in_the_frozen_offers(self):
        tape = Tape(names=("A", "B", "C", "D"))
        signal = tape.sessions[-6]
        notices = {("XNAS:A", "A"): {signal}, ("XNAS:B", "C"): {signal},
                   ("XNAS:C", "B"): {signal}}
        book, fills = self.step(tape, notices)
        self.assertEqual([f.ticker for f in fills], ["XNAS:A", "XNAS:B", "XNAS:C"])
        outcomes = {f.ticker: f for f in fills}
        skipped = outcomes["XNAS:A"]
        self.assertEqual((skipped.status, skipped.reason, skipped.day),
                         ("skipped", "issuer_notice", signal))
        self.assertIsNone(skipped.entry)
        self.assertEqual(outcomes["XNAS:B"].reason, "time")
        self.assertEqual(book.report()["selected"], 3)
        # Existing risk gates take precedence over notice attribution.
        _, halted = self.step(tape, notices, halt="drawdown_limit")
        self.assertTrue(all(f.reason == "drawdown_limit" for f in halted))
        tape.edit(0, volume=10)
        _, small = self.step(tape, notices)
        self.assertEqual(next(f for f in small if f.ticker == "XNAS:A").reason, "size_below_lot")

    def test_review_close_preserves_its_morning_then_sells_at_the_next_open(self):
        tape = Tape()
        review, sale = tape.sessions[-5:-3]
        tape.edit(2, open=103, high=105, low=91, close=92)
        notices = {("XNAS:A", "A"): {review, sale}}
        for factor in (1, 2):
            book, (fill,) = self.step(tape, notices, multiple=factor)
            self.assertEqual((fill.reason, fill.day), ("issuer_notice_exit", sale))
            self.assertEqual(fill.notice_reviewed_on, review)
            self.assertAlmostEqual(float(fill.entry), 100 * (1 + .0005 * factor))
            self.assertAlmostEqual(float(fill.exit), 103 * (1 - .0005 * factor))
            cash = 100000 + fill.quantity * (float(fill.exit) * (1 - .001 * factor)
                                             - float(fill.entry) * (1 + .001 * factor))
            self.assertAlmostEqual(book.report()["ending_cash"], cash)
        tape.edit(2, open=80, high=93, low=79)
        _, (gap,) = self.step(tape, notices)
        self.assertAlmostEqual(float(gap.exit), 79.96)
        tape.edit(1, low=95)
        _, (stopped,) = self.step(tape, notices)
        self.assertEqual((stopped.reason, stopped.day), ("stop", review))
        self.assertIsNone(stopped.notice_reviewed_on)

    def test_exit_respects_actions_charges_and_unavailable_sessions(self):
        tape = FillTest.charged(Tape())
        review, sale = tape.sessions[-4:-2]
        notices = {("XNAS:A", "A"): {review}}
        tape.actions = [{"kind": "split", "factor": 2, "ex_date": sale, "known_before_open": True}]
        tape.edit(3, open=51, high=53, low=50, close=52)
        _, (fill,) = self.step(tape, notices)
        self.assertEqual((fill.day, fill.reason), (sale, "issuer_notice_exit"))
        self.assertAlmostEqual(float(fill.profit), fill.quantity * (2 * 51 * .9995 - 100.05) - 120)
        for reason in ("action_timing", "thin", "locked", "limited", "missing_session"):
            with self.subTest(reason=reason):
                tape.actions[0]["known_before_open"] = reason != "action_timing"
                tape.edit(3, volume=9000 if reason == "thin" else 20000,
                          high=51 if reason == "locked" else 53, low=51 if reason == "locked" else 50,
                          close=51 if reason == "locked" else 52)
                tape.price_limits = {"XNAS:A": {sale: (51, 55)}} if reason == "limited" else {}
                if reason == "missing_session":
                    del tape.series["XNAS:A"][sale]
                book, (failed,) = self.step(tape, notices)
                self.assertEqual((failed.status, failed.day, failed.notice_reviewed_on),
                                 ("unresolved", sale, review))
                self.assertIsNone(failed.profit)
                self.assertEqual(book.report()["halt"], "unknown_exposure")

    def test_final_close_and_unknown_issuer_leave_the_original_book_unchanged(self):
        tape = Tape()
        baseline = compare_strategies(tape)["normal"]["shared_cash"]
        for notices in [None, {}, {("XNAS:A", "A"): {tape.sessions[-1]}},
                        {("XNAS:A", "B"): set(tape.sessions)}]:
            with self.subTest(notices=notices):
                book, (fill,) = self.step(tape, notices)
                self.assertEqual(book.report(), baseline)
                self.assertEqual(fill.reason, "time")
                self.assertIsNone(fill.notice_reviewed_on)
                self.assertNotIn("notice_reviewed_on", fill.report())


class OutcomeIdentityTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fiction.json"
        self.data = fixture(count=208)
        self.sessions = self.data["sessions"]
        self.original = self.data["listings"][0]
        self.original["through"] = self.sessions[204]["date"]
        self.successor = {**self.original, "issuer": "NEW", "from": self.sessions[205]["date"],
                          "known_at": self.sessions[205]["decision"], "through": self.sessions[207]["date"]}
        self.data["listings"].append(self.successor)
        for bar in self.data["bars"][2 * 205:]:
            bar["issuer"] = "NEW-INDEX" if bar["ticker"] == self.data["benchmark"] else "NEW"

    def market(self, index=-1, cutoff=None):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return load_evidence(self.path, date.fromisoformat(self.sessions[index]["date"]), cutoff).market()

    def test_later_issuers_preserve_stopped_loss_and_index_without_reopening_screen(self):
        self.data["bars"][2 * 200]["low"] = 116
        early = self.market(204)
        choices = capture_choices(early, index=199)
        expected = evaluate_choices(early, choices)
        self.assertEqual(expected["outcomes"][0]["reason"], "stop")
        self.assertLess(expected["outcomes"][0]["net_pct"], 0)
        original = compare_strategies(early)
        for _ in range(2):
            self.data["listings"].reverse()
            market = self.market()
            before = market.evidence.input_id
            self.assertEqual(evaluate_choices(market, choices), expected)
            actual = compare_strategies(market)
            for cost in ("normal", "doubled"):
                self.assertEqual(actual[cost], original[cost])
                self.assertIsNotNone(actual[cost]["benchmark"]["total_return_pct"])
            self.assertEqual(market.evidence.input_id, before)
            self.assertIn("ambiguous_listing", market.analyze(self.original["ticker"])["reasons"])
            self.assertNotIn(market.benchmark, market.series)

    def test_late_revision_and_withdrawal_use_current_receipt_clock(self):
        choices = capture_choices(self.market(204), index=199)
        changed = dict(self.data["bars"][2 * 200], revision=1, low=116,
                       received_at=self.sessions[206]["decision"])
        self.data["bars"].append(changed)
        before = self.market(206, datetime.fromisoformat(self.sessions[206]["close"]))
        self.assertEqual(evaluate_choices(before, choices)["outcomes"][0]["reason"], "time")
        market = self.market()
        label = evaluate_choices(market, choices)["outcomes"][0]
        self.assertEqual(label["reason"], "stop")
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(changed["received_at"]))
        self.assertEqual(compare_strategies(market)["normal"]["shared_cash"]["outcomes"], {"time": 1})
        self.data["bars"].append(dict(changed, revision=2, withdrawn=True,
                                      received_at=self.sessions[207]["close"]))
        self.assertEqual(evaluate_choices(self.market(), choices)["outcomes"][0]["status"], "unresolved")

    def test_index_reassignment_is_independent_of_stock_reassignment(self):
        original = compare_strategies(self.market(204))["normal"]
        self.data["listings"].remove(self.successor)
        later = compare_strategies(self.market())["normal"]
        self.assertEqual(later["benchmark"], original["benchmark"])
        self.data["listings"].append(self.successor)
        for bar in self.data["bars"][2 * 205:]:
            if bar["ticker"] == self.data["benchmark"]:
                bar["issuer"] = "LOCAL"
        later = compare_strategies(self.market())["normal"]
        self.assertEqual(later["top_1"], original["top_1"])
        del self.original["through"]
        self.assertEqual(compare_strategies(self.market())["normal"]["top_1"]["unresolved"], 1)

    def test_dividend_of_prior_issuer_can_settle_after_reassignment(self):
        self.data["actions"] = [
            {"ticker": self.original["ticker"], "issuer": "CITY", "kind": "dividend",
             "known_at": self.sessions[200]["decision"], "ex_date": self.sessions[201]["date"],
             "amount": .1, "pay_date": self.sessions[205]["date"], "settled_at": self.sessions[207]["close"]},
            {"ticker": self.original["ticker"], "issuer": "NEW", "kind": "split",
             "known_at": self.sessions[205]["decision"], "ex_date": self.sessions[206]["date"],
             "numerator": 2, "denominator": 1},
        ]
        choices = capture_choices(self.market(204), index=199)
        self.assertEqual(evaluate_choices(self.market(206), choices)["outcomes"][0]["reason"],
                         "dividend_unresolved")
        market = self.market()
        label = evaluate_choices(market, choices)["outcomes"][0]
        self.assertEqual(label["status"], "completed")
        self.assertAlmostEqual(label["net_pct"], 0.146020, places=6)
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(self.sessions[207]["close"]))
        self.assertEqual(compare_strategies(market)["normal"]["shared_cash"]["halt"], "unknown_exposure")

    def test_overlap_window_boundary_and_in_window_conflicts_stay_unresolved(self):
        for through, start in ((205, 205), (203, 204)):
            self.original["through"] = self.sessions[through]["date"]
            self.successor["from"] = self.sessions[start]["date"]
            market = self.market()
            choices = capture_choices(market, index=199)
            self.assertEqual(evaluate_choices(market, choices)["outcomes"][0]["status"], "unresolved")
        self.original["through"] = self.sessions[204]["date"]
        self.successor["from"] = self.sessions[205]["date"]
        self.data["bars"][2 * 201]["issuer"] = "NEW"
        self.data["bars"][2 * 201 + 1]["issuer"] = "NEW-INDEX"
        report = compare_strategies(self.market())["normal"]
        self.assertEqual(report["top_1"]["unresolved"], 1)
        self.assertIsNone(report["benchmark"]["total_return_pct"])


class ComparisonTest(unittest.TestCase):
    def test_common_horizon_stops_both_books_at_the_first_missing_window(self):
        for missing in ("normal", "doubled"):
            with self.subTest(missing=missing):
                tape = Tape(15)
                if missing == "normal":
                    # The stressed book reserved fewer lots and can still exit.
                    tape.cost_bps = 1000
                    tape.edit(10, volume=3000)
                else:
                    # Only the stressed sale price breaches the lower bound.
                    tape.edit(10, low=99.93)
                    tape.price_limits = {"XNAS:A": {tape.sessions[209]: (99.92, 110)}}
                result = compare_strategies(tape)
                common = result["common_horizon"]
                self.assertEqual(common["status"], "partial")
                self.assertEqual(common["first_unknown"], [missing])
                self.assertEqual(common["common_windows"], 1)
                self.assertEqual(common["excluded_windows"], 2)
                self.assertEqual(common["excluded_sessions"], 10)
                self.assertEqual(common["last_common_end"], tape.sessions[204].isoformat())
                self.assertEqual(common["first_excluded_end"], tape.sessions[209].isoformat())
                self.assertIsNone(common["full_net_difference"])
                self.assertIsNone(common["full_return_difference_pp"])
                self.assertIsNone(result[missing]["shared_cash"]["ending_cash"])
                short = Tape()
                short.cost_bps = tape.cost_bps
                first = compare_strategies(short)
                for side, cost in (("baseline", "normal"), ("alternative", "doubled")):
                    summary = common[side]
                    self.assertEqual(summary["name"], cost)
                    self.assertEqual(summary["completed"], 1)
                    self.assertEqual(summary["ending_cash"], first[cost]["shared_cash"]["ending_cash"])
                    self.assertAlmostEqual(summary["cash_change"], summary["ending_cash"] - 100000)
                    self.assertAlmostEqual(summary["max_drawdown_pct"], -summary["total_return_pct"])
                delta = common["alternative"]["ending_cash"] - common["baseline"]["ending_cash"]
                self.assertAlmostEqual(common["common_net_difference"], delta)
                self.assertAlmostEqual(common["common_return_difference_pp"], delta / 1000, 5)
                tape.edit(15, close=110, high=112)
                revised = compare_strategies(tape)
                known = "doubled" if missing == "normal" else "normal"
                self.assertNotEqual(revised[known]["shared_cash"]["ending_cash"],
                                    result[known]["shared_cash"]["ending_cash"])
                self.assertEqual(revised["common_horizon"], common)

    def test_complete_funded_comparison_retains_cash_days_and_drawdown_halts(self):
        tape = Tape(15)
        for offset in (2, 7):
            tape.edit(offset, open=10, low=9, high=11, close=10)
        result = compare_strategies(tape)
        common = result["common_horizon"]
        self.assertEqual(common["status"], "complete")
        self.assertEqual(common["common_windows"], 3)
        self.assertEqual(common["first_unknown"], [])
        self.assertEqual(common["last_common_end"], tape.sessions[-1].isoformat())
        self.assertEqual(common["common_net_difference"], common["full_net_difference"])
        self.assertEqual(common["common_return_difference_pp"], common["full_return_difference_pp"])
        for side, cost in (("baseline", "normal"), ("alternative", "doubled")):
            book = result[cost]["shared_cash"]
            for field in ("selected", "completed", "skipped", "unfilled", "wins", "abstentions",
                          "ending_cash", "total_return_pct", "max_drawdown_pct"):
                self.assertEqual(common[side][field], book[field])
        idle = compare_strategies(Tape(5, ()))["common_horizon"]
        self.assertEqual(idle["baseline"]["abstentions"], 1)
        self.assertEqual(idle["full_net_difference"], 0)

    def test_no_common_window_cannot_infer_zero_from_opening_cash(self):
        for length in (4, 10):
            tape = Tape(length)
            del tape.series["XNAS:A"][tape.sessions[200]]
            common = compare_strategies(tape)["common_horizon"]
            self.assertEqual(common["common_windows"], 0)
            self.assertIsNone(common["last_common_end"])
            self.assertIsNone(common["common_net_difference"])
            self.assertIsNone(common["full_net_difference"])
            self.assertIsNone(common["baseline"]["ending_cash"])
            self.assertIsNone(common["alternative"]["max_drawdown_pct"])
            if length == 10:
                self.assertEqual(common["first_unknown"], ["normal", "doubled"])
                self.assertEqual(common["first_excluded_end"], tape.sessions[204].isoformat())
            else:
                self.assertIsNone(common["first_excluded_end"])

    def test_common_horizon_requires_aligned_contiguous_windows_and_equal_capital(self):
        from stock_pick_lab.economics import _common_horizon

        tape = Tape(15)

        def book(indices, capital=100000):
            portfolio = _Portfolio(capital)
            for i in indices:
                portfolio.step(tape, i, tape.sessions[i+1:i+6], [], _terms(tape, None, capital),
                               tape.series, None)
            return portfolio

        for left, right in [
            (book([199]), book([])), (book([199]), book([204])),
            (book([199]), book([199], 200000)), (book([199, 203]), book([199, 203])),
            (book([199, 209]), book([199, 209])),
        ]:
            with self.assertRaises(ValueError):
                _common_horizon(left, right)

    def test_scheduled_review_matches_itemized_costs_and_detects_changed_manifest_terms(self):
        data = fixture(count=205)
        del data["cost_bps"]
        data["charges"] = {
            "version": 1,
            "buy": [{"name": "fee", "bps": 2, "minimum": 2, "increment": .05}],
            "sell": [{"name": "fee", "fixed": .25, "increment": .01}],
        }
        with TemporaryDirectory() as root:
            path = Path(root) / "fixture.json"
            record = Path(root) / "example.snapshot.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            market = load_evidence(path, date.fromisoformat(data["sessions"][-1]["date"])).market()
            capture(market.at(199).market(), record, economic=True)
            saved = review_archive(market, [record], scheduled=True)
        replay = compare_strategies(market)
        self.assertEqual(saved["normal"]["picks"]["completed"], 1)
        for name in ("normal", "doubled"):
            self.assertEqual(saved["schedule_comparison"][name], replay[name])
        market.charges["buy"][0]["minimum"] = 20
        with self.assertRaisesRegex(ValueError, "changed"):
            compare_strategies(market)

    def test_planned_stop_risk_cannot_consume_more_than_remaining_drawdown_room(self):
        tape = Tape(10)
        # A first-window gap exhausts most of the loss allowance. The next
        # stop trades at the modeled price without another adverse opening.
        tape.edit(2, open=1, low=.5, high=2, close=1)
        tape.edit(6, open=100.44, low=95)
        result = compare_strategies(tape)["normal"]["shared_cash"]
        after_gap = 100000 + 99 * (.9995 * .999 - 100.05 * 1.001)
        reserve = 100.5 * 1.001 - 96 * .9995 * .999
        quantity = int((after_gap - 90000) / reserve)
        expected = after_gap + quantity * (96 * .9995 * .999 - 100.44 * 1.0005 * 1.001)
        self.assertEqual(quantity, 38)
        self.assertAlmostEqual(result["ending_cash"], expected)
        self.assertLessEqual(result["max_drawdown_pct"], 10)
        self.assertEqual(result["completed"], 2)

    def test_known_counts_missing_benchmark_and_doubled_cost(self):
        tape = Tape(10, ("A", "B", "C", "D"))
        tape.edit(5, close=101)
        del tape.series["INDEX:M"][tape.sessions[-2]]
        report = compare_strategies(tape)
        normal = report["normal"]
        self.assertEqual(normal["top_1"]["completed"], 2)
        self.assertEqual(normal["top_1"]["hit_rate_pct"], 50)
        self.assertEqual(normal["top_3"]["selected"], 6)
        self.assertEqual(normal["top_3"]["unselected"], 2)
        lift = normal["comparisons"]["top_1"]["eligible_pool"]
        self.assertEqual(lift["hit_rate_lift_pp"], 37.5)
        self.assertEqual(lift["matched_hit_rate_dates"], 2)
        self.assertEqual(normal["eligible_pool"]["selected"], 8)
        self.assertEqual(normal["random_3"]["selected"], 6)
        self.assertEqual(normal["trend_1"]["selected"], 2)
        self.assertEqual(normal["cash"]["total_return_pct"], 0)
        self.assertIsNone(normal["benchmark"]["total_return_pct"])
        self.assertLess(report["doubled"]["top_1"]["mean_trade_net_pct"],
                        normal["top_1"]["mean_trade_net_pct"])
        self.assertEqual(report, compare_strategies(tape))

    def test_unknown_is_distinct_from_cash_and_blocks_new_funding(self):
        tape = Tape(10)
        del tape.series["XNAS:A"][tape.sessions[-8]]
        result = compare_strategies(tape)["normal"]
        self.assertEqual(result["top_1"]["completed"], 1)
        self.assertEqual(result["top_1"]["unresolved"], 1)
        self.assertIsNone(result["top_1"]["total_return_pct"])
        self.assertIsNone(result["shared_cash"]["max_drawdown_pct"])
        self.assertEqual(result["shared_cash"]["completed"], 0)
        self.assertEqual(result["shared_cash"]["outcomes"]["unknown_exposure"], 1)
        trace = result["shared_cash"]["first_halt"]
        self.assertEqual(trace["signal"], tape.sessions[199].isoformat())
        self.assertEqual(trace["assessed_on"], tape.sessions[204].isoformat())
        self.assertEqual(trace["unresolved"], [{"ticker": "XNAS:A", "reason": "missing_session",
                                                "date": tape.sessions[-8].isoformat()}])
        tape = Tape(5, ())
        result = compare_strategies(tape)["normal"]
        self.assertEqual(result["top_3"]["total_return_pct"], 0)
        self.assertIsNone(result["top_3"]["hit_rate_pct"])

    def test_duplicate_issuer_no_backfill_or_capital_reuse_within_window(self):
        tape = Tape(5, ("A", "B", "C", "D"))
        tape.rows[1]["issuer"] = "A"
        shared = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(shared["selected"], 3)
        self.assertEqual(shared["outcomes"]["duplicate_issuer"], 1)
        self.assertLessEqual(shared["max_entry_exposure_pct"], 20)
        self.assertLess(shared["ending_cash"], 100000)

    def test_unknown_or_correlated_exposure_and_exact_cash(self):
        tape = Tape(5, ("A", "B"))
        shared = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(shared["outcomes"]["correlation_unknown"], 1)
        for key in ("XNAS:A", "XNAS:B"):
            tape.edit(-5, key, close=101)
        result = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(result["outcomes"]["correlation_limit"], 1)
        expected = 100000 + 99 * (99.95 * .999 - 100.05 * 1.001)
        self.assertAlmostEqual(result["ending_cash"], expected)
        self.assertAlmostEqual(result["gross_turnover_pct"], 19.8)

    def test_sector_and_total_funding_apply_before_gap_and_do_not_recycle_cash(self):
        tape = Tape(5, ("A", "B", "C"))
        for i, row in enumerate(tape.rows):
            row["sector"] = "group" if i < 2 else "other"
            tape.edit(-10 - i, row["ticker"], close=101)
        tape.edit(1, open=101)
        shared = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(shared["outcomes"]["size_below_lot"], 1)
        self.assertEqual(shared["outcomes"]["open_gap"], 1)
        self.assertEqual(shared["completed"], 1)
        self.assertLessEqual(shared["max_entry_exposure_pct"], 10)

    def test_drawdown_gate_after_adverse_gaps(self):
        tape = Tape(15)
        for offset in (2, 7):
            tape.edit(offset, open=10, low=9, high=11, close=10)
        shared = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(shared["completed"], 2)
        self.assertEqual(shared["halt"], "drawdown_limit")
        self.assertEqual(shared["first_halt"]["assessed_on"], tape.sessions[209].isoformat())
        self.assertEqual(shared["first_halt"]["unresolved"], [])
        self.assertEqual(shared["outcomes"]["drawdown_limit"], 1)
        self.assertGreater(shared["max_drawdown_pct"], 10)

    def test_late_receipt_keeps_funded_cash_unknown_but_can_resolve_historical_label(self):
        data = fixture(count=210)
        data["bars"][2 * 201]["received_at"] = data["sessions"][205]["decision"]
        with TemporaryDirectory() as root:
            path = Path(root) / "fiction.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            market = load_evidence(path, date.fromisoformat(data["sessions"][-1]["date"])).market()
        result = compare_strategies(market)
        self.assertEqual(result["normal"]["fee_bps_round_trip"], 17)
        self.assertEqual(result["doubled"]["fee_bps_round_trip"], 34)
        self.assertEqual(result["normal"]["top_1"]["completed"], 1)
        self.assertEqual(result["normal"]["top_1"]["abstentions"], 1)
        self.assertIsNone(result["normal"]["shared_cash"]["ending_cash"])
        self.assertEqual(result["normal"]["shared_cash"]["halt"], "unknown_exposure")
        choices = capture_choices(market, index=199)
        label = evaluate_choices(market, choices)["outcomes"][0]
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(data["sessions"][205]["decision"]))
        self.assertIsNone(Tape().outcome()["label_available_at"])

    def test_label_clock_requires_maturity_and_honors_later_settlement(self):
        data = fixture(count=209)
        sessions = data["sessions"]
        data["actions"] = [
            {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend",
             "known_at": sessions[200]["decision"], "ex_date": sessions[201]["date"],
             "amount": .1, "pay_date": sessions[205]["date"], "settled_at": sessions[207]["close"]},
        ]
        with TemporaryDirectory() as root:
            path = Path(root) / "fiction.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            market = load_evidence(path, date.fromisoformat(sessions[-1]["date"])).market()
            early = load_evidence(path, date.fromisoformat(sessions[206]["date"])).market()
        choices = capture_choices(early, index=199)
        incomplete = evaluate_choices(early, choices)["outcomes"][0]
        self.assertEqual(incomplete["status"], "unresolved")
        self.assertIsNone(incomplete["label_available_at"])
        label = evaluate_choices(market, choices)["outcomes"][0]
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(sessions[207]["close"]))

    def test_late_action_review_delays_a_first_day_stop_even_without_distributions(self):
        data = fixture(count=208)
        sessions = data["sessions"]
        data["bars"][2 * 200]["low"] = 116
        sessions[200]["actions_reviewed_at"] = sessions[206]["decision"]
        with TemporaryDirectory() as root:
            path = Path(root) / "fiction.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            pending = load_evidence(path, date.fromisoformat(sessions[204]["date"])).market()
            market = load_evidence(path, date.fromisoformat(sessions[-1]["date"])).market()
        choices = capture_choices(pending, index=199)
        self.assertEqual(evaluate_choices(pending, choices)["outcomes"][0]["status"], "unresolved")
        label = evaluate_choices(market, choices)["outcomes"][0]
        self.assertEqual(label["date"], sessions[200]["date"])
        self.assertEqual(label["reason"], "stop")
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(sessions[206]["decision"]))

    def test_benchmark_requires_the_same_calendar_coverage_as_fills(self):
        data = fixture(count=205)
        session = data["sessions"][202]
        session.update(calendar_known_at=session["close"],
                       calendar_expires_at=data["sessions"][-1]["decision"])
        with TemporaryDirectory() as root:
            path = Path(root) / "fiction.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            market = load_evidence(path, date.fromisoformat(data["sessions"][-1]["date"])).market()
        result = compare_strategies(market)["normal"]
        self.assertIsNone(result["benchmark"]["total_return_pct"])
        self.assertEqual(result["comparisons"]["top_1"]["benchmark"]["matched_windows"], 0)

    def test_cannot_mature_a_window_before_the_last_decision_clock(self):
        data = fixture(count=205)
        # All receipts are present but the last scheduled decision is still ahead.
        day = date.fromisoformat(data["sessions"][-1]["date"])
        early = datetime.fromisoformat(data["bars"][-1]["received_at"])
        with TemporaryDirectory() as root:
            path = Path(root) / "fiction.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            before = load_evidence(path, day, early).market()
            after = load_evidence(path, day).market()
        choices = capture_choices(before, index=199)
        self.assertEqual(evaluate_choices(before, choices)["status"], "pending")
        self.assertEqual(compare_strategies(before)["windows"], 0)
        label = evaluate_choices(after, choices)["outcomes"][0]
        self.assertEqual(datetime.fromisoformat(label["label_available_at"]),
                         datetime.fromisoformat(data["sessions"][-1]["decision"]))

    def test_international_and_input_bounds(self):
        for region, index in DEMO_MARKETS.items():
            with self.subTest(region=region):
                market = Market(list(_generate(region)), date(2025, 12, 31), index)
                result = compare_strategies(market)
                self.assertEqual(result["windows"], 50)
                self.assertFalse(result["verified_accuracy"])
                json.dumps(result, allow_nan=False)
        for bad in (True, -2, float("inf"), float("nan"), 1001):
            with self.assertRaises(ValueError):
                compare_strategies(Tape(), cost_bps=bad)
        for bad in (False, 0, float("inf")):
            with self.assertRaises(ValueError):
                compare_strategies(Tape(), capital=bad)
