"""Contradictory receipts on fictional independent and shared-cash positions."""

import unittest
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.horizon_account import _Lot
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_sale import _Position, replay_sale
from stock_pick_lab.quantity_metrics import reprice
from tests.test_horizon_position import reserved, session
from tests.test_horizon_sale import action, bar, history, inputs


def _funded(data, *, adverse=False, notice=None, **kwargs):
    view, args = reserved(data, **kwargs)
    row, signal, period, terms, plan, _ = args
    position = HorizonPosition(*args, adverse=adverse)
    for day in range(1, len(period) + 1):
        result = position.advance(session(view, day), notice_exit=day == notice)
        if result["status"] != "holding":
            break
    assert result["status"] == "completed"
    return _Lot(dict(row, rank=1), plan, signal, position), result, terms


class SaleIntegrityTests(unittest.TestCase):
    def test_completed_sale_cannot_omit_whole_shares_or_execution_evidence(self):
        result = replay_sale(*inputs(history()))
        for key, changes in (("quantity", [True, 0, 1.5, 98]), ("exit_quantity", [True, 0, 1.5, 98]),
                             ("exit", [0, float("inf"), float("nan"), 101]),
                             ("entry", [0, float("inf"), float("nan")]),
                             ("held_quantity", [1, True]), ("entry_day", [None, "2020-01-99"])):
            for change in changes:
                with self.subTest(key=key, change=change), self.assertRaises(ValueError):
                    summarize([({}, dict(result, **{key: change}), None)])
        for key in ("entry", "quantity", "exit_quantity", "attempts", "planned_quantity", "entry_day",
                    "sale_labels", "label_available_at", "adjustments"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize([({}, {k: v for k, v in result.items() if k != key}, None)])

    def test_missing_or_fabricated_attempts_and_early_receipts_do_not_grade(self):
        data = history()
        bar(data, 1, high=108, volume=15000, received_at=data["sessions"][201]["open"])
        bar(data, 2, open=104, high=105)
        bar(data, 3, open=93, low=92)
        result = replay_sale(*inputs(data), retry_after_receipt=True)
        self.assertEqual(summarize([({}, result, None)])["completed"], 1)
        for edit in (
            lambda r: r.update(target_trigger_day=r["day"]),
            lambda r: r["retry_days"].pop(),
            lambda r: r["attempts"].pop(0),
            lambda r: r["attempts"][0].update(blocked_by=None),
            lambda r: r["attempts"][0].update(reason="stop"),
            lambda r: r["attempts"][1].update(after_refusal=True),
            lambda r: r.update(target_refusal_received_at=r["retry_opened_at"]),
            lambda r: r["attempts"][-1].update(required_shares=r["quantity"] - 1),
            lambda r: r["attempts"][-1].update(available_shares=0),
            lambda r: r["attempts"][-1].update(raw=103),
        ):
            disputed = deepcopy(result)
            edit(disputed)
            with self.assertRaises(ValueError):
                summarize([({}, disputed, None)])

    def test_independent_receipts_must_match_live_state_and_terminal(self):
        original = _Position.settle
        for field in ("exit_day", "entry", "entry_open", "net_pnl", "quantity", "reason"):
            def alter(lot, *args, field=field, **kwargs):
                result = original(lot, *args, **kwargs)
                if field == "exit_day":
                    result["day"] = result["attempts"][-1]["date"] = result["entry_day"]
                elif field == "entry_open":
                    lot.entry_open = Fraction(101)
                elif field == "reason":
                    result["reason"] = result["attempts"][-1]["reason"] = "target"
                elif field == "quantity":
                    result["quantity"] = result["planned_quantity"] = result["exit_quantity"] = 98
                    result["attempts"][-1]["required_shares"] = 98
                else:
                    result[field] += .01
                return result

            with self.subTest(field=field), patch.object(_Position, "settle", alter), self.assertRaises(ValueError):
                replay_sale(*inputs(history()))

    def test_funded_and_repriced_sales_reject_the_same_fabricated_ledger(self):
        data = history()
        bar(data, 2, open=93, low=89)
        lot, receipt, terms = _funded(data)
        for edit in (
            lambda r: r.update(status="unresolved"),
            lambda r: r.update(entry_day=r["day"], charge_timing="same_session"),
            lambda r: r.update(quantity=98, exit_quantity=98, planned_quantity=98),
            lambda r: r.update(entry=100.06),
            lambda r: r.update(exit=1),
            lambda r: r.update(net_pnl=r["net_pnl"] + .01),
            lambda r: r["attempts"][-1].update(stop=99),
            lambda r: r["attempts"][-1].update(raw=90),
        ):
            disputed = deepcopy(receipt)
            edit(disputed)
            with self.assertRaises(ValueError):
                lot.sale(disputed)
            with self.assertRaises(ValueError):
                reprice(lot.position, disputed, terms)
        with self.assertRaises(ValueError):
            reprice(lot.position, receipt, replace(terms, multiple=2))

    def test_legitimate_stops_recurring_targets_splits_and_notice_after_block(self):
        stop = history()
        bar(stop, 2, open=94, low=89)
        target = history()
        bar(target, 1, high=109)
        level = Fraction(96) - Fraction(1, 7)
        split = history()
        action(split, 1, kind="split", numerator=2, denominator=1)
        bar(split, 1, open=50, high=51, low=49, close=50)
        action(split, 2, kind="split", numerator=2, denominator=1)
        bar(split, 2, open=25, high=27, low=24.5, close=26)
        notice = history()
        bar(notice, 1, high=108, volume=15000)
        for data, options, reason in ((stop, {}, "stop"), (stop, {"adverse": True}, "stop"),
                                     (target, {"levels": (level, 300 - 2 * level)}, "target"),
                                     (split, {}, "target"), (notice, {"notice": 2}, "issuer_notice_exit")):
            lot, receipt, terms = _funded(data, **options)
            self.assertEqual(lot.sale(receipt)["reason"], reason)
            self.assertEqual(len(reprice(lot.position, receipt, terms)), 4)
