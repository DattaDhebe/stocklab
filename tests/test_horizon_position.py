"""Synthetic daily marks for reservations made before any opening observation."""

import json
import unittest
from datetime import timedelta
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.economics import _size
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_position import HorizonPosition
from tests.test_horizon_sale import action, bar, history, inputs


def reserved(data, multiple=1, **kwargs):
    view, row, signal, period, terms, _, levels = inputs(data, multiple=multiple, capital=100000, **kwargs)
    plan = _size(view, row, signal, terms, Decimal(10030), Decimal(500))
    return view, [row, signal, period, terms, plan, levels]


def session(view, day):
    return view.at(199 + day).market()


class PositionTests(unittest.TestCase):
    def test_first_mark_without_future_evidence_and_without_resizing(self):
        data = history(90, buy_tax_bps=20, sell_tax_bps=10)
        bar(data, 1, open=99.5, close=101)
        view, args = reserved(data)
        position = HorizonPosition(*args)
        self.assertEqual((position.cost, position.value, position.proceeds), (0, 0, 0))
        # The file available today has no future calendar, receipts or prices.
        prefix = dict(data, sessions=data["sessions"][:201], bars=data["bars"][:402])
        today = Evidence(_Manifest(prefix), view.sessions[200], None).market()
        mark = position.advance(today)
        self.assertEqual(mark["status"], "holding")
        self.assertEqual(mark["day"], today.as_of.isoformat())
        self.assertEqual(mark["quantity"], 99)  # today's open could afford 100
        self.assertIsNone(mark["net_pnl"])
        self.assertEqual(position.buy_gross, Decimal("99.54975") * 99)
        self.assertEqual(position.cost, position.buy_gross * Decimal("1.003"))
        self.assertLessEqual(position.cost, args[4]["reserved"])
        self.assertEqual(position.value, Decimal(9999))
        self.assertEqual((position.proceeds, position.sale_gross), (0, 0))
        for d in range(2, 91):
            result = position.advance(session(view, d))
        self.assertEqual((result["status"], result["reason"]), ("completed", "time"))
        self.assertEqual(position.value, 0)
        self.assertEqual(position.sale_gross, Decimal("99.95") * 99)
        self.assertEqual(position.proceeds, position.sale_gross * Decimal(".998"))
        self.assertEqual(position.proceeds - position.cost, Decimal(str(result["net_pnl"])))
        json.dumps([mark, result], allow_nan=False)

    def test_gap_capacity_lock_and_limit_never_purchase_fewer_shares(self):
        for changes, status, reason in (
            ({"open": 100.5}, "unfilled", "slipped_gap"),
            ({"open": 99.49}, "unfilled", "open_gap"),
            ({"volume": 9899}, "unfilled", "entry_capacity"),
            ({"low": 100, "high": 100}, "unresolved", "entry_locked_or_limited"),
            ({"limit_down": 90, "limit_up": 100.05, "high": 100.05}, "unresolved", "entry_locked_or_limited"),
        ):
            data = history()
            bar(data, 1, **changes)
            view, args = reserved(data)
            p = HorizonPosition(*args, adverse=True)
            result = p.advance(session(view, 1))
            self.assertEqual((result["status"], result["reason"]), (status, reason))
            self.assertEqual((p.cost, p.value, p.buy_gross, p.sale_gross, p.proceeds), (0, 0, 0, 0, 0))
            with self.assertRaises(ValueError):
                p.advance(session(view, 2))

    def test_prior_volume_and_quote_scale_survive_a_gap_through_the_stop(self):
        data = history(unit_scale=.01, lot_size=10)
        bar(data, 0, volume=3999)  # 39 eligible shares, three whole lots
        bar(data, 2, open=93, low=90)
        view, args = reserved(data)
        for adverse, raw in ((False, 93), (True, 90)):
            p = HorizonPosition(*args, adverse=adverse)
            mark = p.advance(session(view, 1))
            self.assertEqual(mark["quantity"], 30)
            self.assertEqual(p.value, 30)
            self.assertEqual(p.buy_gross, Decimal("30.015"))
            result = p.advance(session(view, 2))
            self.assertEqual(result["reason"], "stop")
            self.assertEqual(result["attempts"][0]["stop_gap_per_share"], 3)
            self.assertEqual(p.sale_gross, Decimal(".9995") * raw * 30 / 100)
            self.assertEqual(p.proceeds - p.cost, Decimal(str(result["net_pnl"])))

    def test_adverse_stop_cannot_use_the_low_when_it_is_at_a_price_limit(self):
        data = history()
        bar(data, 1, low=90, limit_down=90, limit_up=110)
        view, args = reserved(data)
        ordinary = HorizonPosition(*args)
        self.assertEqual(ordinary.advance(session(view, 1))["status"], "completed")
        adverse = HorizonPosition(*args, adverse=True)
        result = adverse.advance(session(view, 1))
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["attempts"][0]["blocked_by"], "price_limit")
        self.assertEqual(adverse.proceeds, 0)

    def test_recurring_target_retains_all_billed_digits_in_the_ledger(self):
        data = history()
        bar(data, 1, high=109)
        stop = 96 - Fraction(1, 7)
        view, args = reserved(data, levels=(stop, 300 - 2 * stop))
        p = HorizonPosition(*args)
        self.assertEqual(p.advance(session(view, 1))["reason"], "target")
        with localcontext(prec=200):
            self.assertEqual(p.proceeds, p.sale_gross - p.sale_charges)

    def test_precommitted_reservations_and_chronology(self):
        view, args = reserved(history())
        plan = args[4]
        for changes in ({"quantity": 98}, {"issuer": "OTHER"}, {"volume": 100},
                        {"planned_stop_loss": 0}, {"reserved": 1}, {"budget": 10000}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                HorizonPosition(*args[:4], dict(plan, **changes), args[5])
        for period in (args[2][:5], args[2][::-1], args[2][1:] + args[2][-1:]):
            with self.assertRaises(ValueError):
                HorizonPosition(*args[:2], period, *args[3:])
        p = HorizonPosition(*args)
        first = session(view, 1)
        for difference in (-1, 1):
            cutoff = first.evidence.cutoff + timedelta(microseconds=difference)
            custom = Evidence(first.evidence._source, first.as_of, cutoff).market()
            with self.assertRaises(ValueError):
                p.advance(custom)
        with self.assertRaises(ValueError):
            p.advance(view)
        with self.assertRaises(ValueError):
            p.advance(first, notice_exit=True)
        plan["quantity"] = 1
        self.assertEqual(p.advance(first)["quantity"], 99)
        with self.assertRaises(ValueError):
            p.advance(first)
        with self.assertRaises(ValueError):
            p.advance(session(view, 3))
        changed = session(view, 2)
        changed.cost_bps += 1
        with self.assertRaises(ValueError):
            p.advance(changed)

    def test_first_split_changes_reserved_quantity_then_held_split_adjusts_sale(self):
        data = history()
        action(data, 1, kind="split", numerator=2, denominator=1)
        bar(data, 1, open=50, high=51, low=49, close=50)
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=25, high=27, low=24.5, close=25)
        view, args = reserved(data)
        p = HorizonPosition(*args)
        self.assertEqual(p.advance(session(view, 1))["held_quantity"], 198)
        self.assertEqual(p.value, 9900)
        result = p.advance(session(view, 2))
        self.assertEqual((result["quantity"], result["exit_quantity"], result["held_quantity"]), (198, 396, 0))
        self.assertEqual(result["reason"], "target")
        self.assertEqual(p.sale_gross, Decimal("26.9865") * 396)
        data["actions"][0].update(numerator=1, denominator=2)
        view, args = reserved(data)
        result = HorizonPosition(*args).advance(session(view, 1))
        self.assertEqual((result["status"], result["reason"]), ("unresolved", "unsupported_split"))

    def test_no_retroactive_repair_of_late_receipts_identity_or_unknown_actions(self):
        for missing in ("receipt", "inventory", "identity", "unpaid", "late_action"):
            data = history()
            if missing == "receipt":
                bar(data, 2, received_at=data["sessions"][202]["close"])
            if missing == "inventory":
                del data["sessions"][201]["actions_reviewed_at"]
            if missing == "unpaid":
                action(data, 2, kind="dividend", amount=1, pay_date=data["sessions"][202]["date"],
                       settled_at=data["sessions"][202]["close"])
            if missing == "late_action":
                action(data, 1, kind="split", numerator=2, denominator=1)
                data["actions"][0]["known_at"] = data["sessions"][201]["open"]
            view, args = reserved(data)
            p = HorizonPosition(*args)
            self.assertEqual(p.advance(session(view, 1))["status"], "holding")
            second = session(view, 2)
            if missing == "identity":
                second.evidence.issuers[args[0]["ticker"]] = "NEW"
            result = p.advance(second)
            self.assertEqual(result["status"], "unresolved", missing)
            self.assertIsNone(result["net_return"])
            self.assertEqual((p.value, p.proceeds), (0, 0))
            self.assertGreater(p.cost, 0)
            with self.assertRaises(ValueError):
                p.advance(session(view, 3))

    def test_settled_dividend_is_marked_but_released_only_with_sale(self):
        data = history()
        action(data, 2, kind="dividend", amount=10, pay_date=data["sessions"][201]["date"],
               settled_at=data["sessions"][201]["close"])
        bar(data, 2, open=90, low=89, high=91, close=90)
        bar(data, 3, open=90, low=89, high=98, close=97)
        view, args = reserved(data)
        p = HorizonPosition(*args)
        p.advance(session(view, 1))
        mark = p.advance(session(view, 2))
        self.assertEqual(mark["distributions"], 990)
        self.assertEqual((p.distributions, p.value, p.proceeds), (990, 9900, 0))
        result = p.advance(session(view, 3))
        self.assertTrue(result["win"])
        self.assertFalse(result["sale_rise"])
        self.assertEqual(p.proceeds, p.sale_gross - p.sale_charges + 990)
        self.assertEqual(p.proceeds - p.cost, Decimal(str(result["net_pnl"])))

    def test_adverse_stop_and_same_day_session_charges(self):
        line = {"name": "ticket", "increment": .01, "fixed": 1}
        fees = {"version": 2, "buy": [line], "sell": [line], "session": [dict(line, name="day", fixed=2)]}
        data = history(cost_bps=0, charges=fees)
        bar(data, 1, low=92, high=108)
        view, args = reserved(data, multiple=2)
        for adverse, raw in ((False, 96), (True, 92)):
            with localcontext() as context:
                context.prec = 2
                context.traps[Inexact] = True
                p = HorizonPosition(*args, adverse=adverse)
                result = p.advance(session(view, 1))
                cost = p.cost
            self.assertEqual(result["reason"], "stop")
            self.assertEqual(result["attempts"][0]["raw"], raw)
            self.assertEqual(result["costs"], 8)
            self.assertEqual(cost, Decimal("100.1") * 99 + 6)
            self.assertEqual(p.proceeds, Decimal(".999") * raw * 99 - 2)
            self.assertEqual(p.proceeds - cost, Decimal(str(result["net_pnl"])))

    def test_target_retry_uses_next_open_and_does_not_mutate_an_old_mark(self):
        data = history()
        bar(data, 1, high=108, volume=15000)
        bar(data, 2, open=94, low=93)
        view, args = reserved(data)
        p = HorizonPosition(*args, adverse=True)
        mark = p.advance(session(view, 1))
        self.assertEqual(mark["attempts"][0]["available_shares"], 51)
        mark["attempts"][0]["raw"] = 1
        result = p.advance(session(view, 2))
        self.assertEqual(mark["retry_days"], [])
        self.assertEqual(result["attempts"][0]["raw"], 108)
        self.assertEqual((result["reason"], result["exit"]), ("target_retry", 93.953))
        self.assertEqual(result["label_available_at"], session(view, 2).evidence.cutoff.isoformat())

    def test_notice_sale_is_at_open_capped_by_target_or_unresolved(self):
        for opening, limits, blocked in ((94, {}, False), (110, {}, False),
                                         (110, {"limit_down": 90, "limit_up": 110}, True),
                                         (100, {"volume": 9899}, True)):
            data = history()
            bar(data, 2, open=opening, high=110, low=91, **limits)
            view, args = reserved(data)
            p = HorizonPosition(*args, adverse=True)
            p.advance(session(view, 1))
            result = p.advance(session(view, 2), notice_exit=True)
            self.assertEqual(result["attempts"][0]["reason"], "issuer_notice_exit")
            if blocked:
                self.assertEqual(result["status"], "unresolved")
                self.assertEqual(p.proceeds, 0)
            else:
                self.assertEqual(result["reason"], "issuer_notice_exit")
                self.assertEqual(result["exit"], float(Decimal(".9995") * min(opening, 108)))
