"""Restored sale evidence must agree with the recorded protection and outcome."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction

from stock_pick_lab.horizon_account_metrics import compare_sales, sales_summary
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.peer_learning import PeerWalk
from stock_pick_lab.sale_integrity import check_receipt
from tests.test_horizon_account_metrics import sale as booked
from tests.test_horizon_sale import action, bar, history, run_sale
from tests.test_peer_learning import FORECAST, features
from tests.test_sale_integrity import _funded


class ExitConsistencyTests(unittest.TestCase):
    def test_a_win_cannot_be_relabelled_as_a_stop_by_moving_both_protective_levels(self):
        data = history()
        bar(data, 2, high=109)
        sale = run_sale(data)
        self.assertTrue(sale["win"])
        self.assertEqual(sale["reason"], "target")
        sale.update(reason="stop", target_trigger_day=None)
        sale["attempts"][0].update(reason="stop", opening=109, stop=108, target=112)
        with self.assertRaises(ValueError):
            summarize([({}, sale, None)])
        sale.update(initial_stop=108, initial_target=112)
        with self.assertRaises(ValueError):
            summarize([({}, sale, None)])

    def test_alternate_spellings_do_not_bypass_canonical_execution_states(self):
        data = history()
        bar(data, 3, high=110)
        sale = run_sale(data)
        for reason in ("Stop", "STOP ", "target-retry", "Target Retry", "target__retry"):
            sale["reason"] = sale["attempts"][0]["reason"] = reason
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                check_receipt(sale)
            with self.assertRaises(ValueError):
                sales_summary([booked(0, "2", reason=reason)])

    def test_opening_priority_and_stop_shortfall_are_not_optional(self):
        for changes, replacement in (
            ({"high": 109}, {"opening": 94, "stop_gap_per_share": 2}),
            ({"low": 95}, {"opening": 110, "target_capped": True, "target_cap_per_share": 2}),
            ({"open": 94, "low": 92}, {"stop_gap_per_share": 0}),
            ({"open": 110, "high": 112}, {"target_capped": False}),
            ({"open": 110, "high": 112}, {"target_cap_per_share": 1}),
            ({}, {"opening": 95, "stop_gap_per_share": 1}),
        ):
            data = history()
            bar(data, 3, **changes)
            sale = run_sale(data)
            check_receipt(sale)
            sale["attempts"][-1].update(replacement)
            with self.subTest(changes=changes, replacement=replacement), self.assertRaises(ValueError):
                check_receipt(sale)

    def test_retry_cannot_substitute_a_different_slippage_or_change_a_previous_refusal(self):
        data = history()
        bar(data, 1, high=109, volume=15000)
        bar(data, 2, open=108, high=110)
        sale = run_sale(data)
        self.assertEqual(sale["reason"], "target_retry")
        for update in (
            lambda row: row["attempts"][0].update(slipped=107.892),
            lambda row: row["attempts"][0].update(opening=98),
            lambda row: row["attempts"][-1].update(stop=94),
            lambda row: row.update(gross_return=.8),
            lambda row: row.update(entry=102),
        ):
            changed = deepcopy(sale)
            update(changed)
            with self.subTest(update=update), self.assertRaises(ValueError):
                summarize([({}, changed, None)])
        sale["exit"] = sale["attempts"][-1]["slipped"] = 99
        with self.assertRaises(ValueError):
            check_receipt(sale)

    def test_split_and_recurring_levels_stay_attached_to_their_effective_dates(self):
        data = history()
        bar(data, 1, high=109, volume=15000)
        action(data, 2, kind="split", numerator=3, denominator=1)
        bar(data, 2, open=37, low=35, high=38, close=36)
        stop = Fraction(96) - Fraction(1, 7)
        for multiple in (1, 2):
            sale = run_sale(data, levels=(stop, 300 - 2 * stop), multiple=multiple)
            self.assertEqual(sale["reason"], "target_retry")
            check_receipt(sale)
            for adjust in (False, True):
                changed = deepcopy(sale)
                changed["attempts"][-1]["stop"] = 30
                if adjust:
                    changed["adjustments"][0]["stop"] = 30
                with self.assertRaises(ValueError):
                    check_receipt(changed)

    def test_funded_stress_stop_can_be_below_a_gap_but_the_gap_uses_the_open(self):
        data = history()
        bar(data, 2, open=94, low=91)
        lot, sale, _ = _funded(data, adverse=True)
        self.assertEqual(lot.sale(sale)["reason"], "stop")
        sale["attempts"][0]["stop_gap_per_share"] = 5
        with self.assertRaises(ValueError):
            check_receipt(sale, funded=True)

    def test_rounded_target_tie_preserves_a_real_subcent_gap(self):
        data = history()
        bar(data, 2, open=108, high=109)
        stop = Fraction(96) + Fraction(1, 10**22)
        sale = run_sale(data, levels=(stop, 300 - 2 * stop))
        attempt = sale["attempts"][0]
        self.assertEqual(attempt["opening"], attempt["target"])
        self.assertTrue(attempt["target_capped"])
        self.assertGreater(attempt["target_cap_per_share"], 0)
        check_receipt(sale)

    def test_a_disputed_retry_cannot_supply_a_later_training_label(self):
        data = history()
        bar(data, 1, high=108, volume=15000)
        bar(data, 2, open=106, high=108)
        sale = run_sale(data)
        start = date.fromisoformat(data["sessions"][199]["date"])
        end = date.fromisoformat(data["sessions"][-1]["date"])
        for case in ("changed_cap", "changed_level", "missing_refusal"):
            walk = PeerWalk()
            walk.begin(start)
            proposal = walk.project(FORECAST, features())
            disputed = deepcopy(sale)
            if case == "changed_cap":
                disputed["attempts"][-1].update(target_capped=True, target_cap_per_share=1.0)
            elif case == "changed_level":
                disputed["attempts"][-1]["target"] += 1
            else:
                disputed["attempts"].pop(0)
            with self.subTest(case=case), self.assertRaises(ValueError):
                walk.record(proposal, end, {"coverage": {"complete": True}, "normal": disputed})
            walk.begin(end + timedelta(days=1))
            self.assertEqual(walk.report()["market"]["training_sales"], 0)

    def test_compact_accounts_cannot_have_an_immediate_retry_notice_or_timeout(self):
        for reason in ("time", "issuer_notice_exit", "target_retry"):
            row = booked(0, "10", reason=reason)
            row["day"] = row["entry_day"]
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                sales_summary([row])

    def test_explicit_funded_sale_quantities_bind_price_direction_independent_of_income(self):
        before = booked(0, "2")
        dividend = dict(before, exit_quantity=20, exit=49.99, sale_rise=False)
        self.assertEqual(sales_summary([dividend])["wins"], 1)
        with self.assertRaises(ValueError):
            compare_sales([before], [dict(dividend, sale_rise=True)])
        # A rounded price tie cannot disprove an exact sub-cent rise.
        tied = dict(booked(0, "1e-40", "0"), exit_quantity=10)
        self.assertEqual(sales_summary([tied])["sale_rises"], 1)
