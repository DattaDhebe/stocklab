"""Contradictory receipts must not release hypothetical cash or count as a sale."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from stock_pick_lab import economics
from stock_pick_lab.charges import ChargeBill
from tests.test_economics import Tape


class RefusedReceiptsTests(unittest.TestCase):
    def setUp(self):
        self.market = Tape()
        self.signal = self.market.sessions[199]
        self.period = self.market.sessions[200:]
        self.terms = economics._terms(self.market, None, 100000)
        self.plan = self.market.capture()["choices"][0]

    def fill(self, **kwargs):
        return economics._fill(self.market, self.plan, self.signal, self.period, self.terms, **kwargs)

    def step(self, book):
        return book.step(self.market, 199, self.period, self.market.rows, self.terms, self.market.series, None)

    def reject(self, receipt):
        with self.assertRaises(ValueError):
            receipt.report()
        stats = economics._Stats()
        with self.assertRaises(ValueError):
            stats.add([receipt], 1)
        self.assertEqual(stats, economics._Stats())

    def test_unfilled_has_no_shares_receipts_or_realized_cash_even_zero_or_boolean(self):
        self.market.edit(1, open=103)
        refused = self.fill()
        self.assertEqual((refused.status, refused.reason), ("unfilled", "open_gap"))
        self.assertEqual(refused.report()["quantity"], 0)
        bill = ChargeBill((), Decimal(0))
        for field, values in {
            "quantity": (False, True, 1, -1, 0.), "turnover": (False, 0., Decimal(".1")),
            "outlay": (False, 0., Decimal(".1")), "entry": (False, Decimal(0)), "exit": (False, Decimal(0)),
            "profit": (False, Decimal(0)), "gross_pnl": (False, Decimal(0)), "sale_above_entry": (False,),
            "buy_charges": (bill,), "sell_charges": (bill,), "charge_timing": ("same_session",),
            "proxy_quantity": (True, 1), "entry_blocker": ("price_limit",),
            "exit_capacity": ({"blocked_by": "volume"},), "notice_reviewed_on": (self.signal,),
            "label_available_at": (datetime(2025, 1, 1, tzinfo=UTC),), "day": (self.period[-1],),
            "reason": ("approved", "conditional_open", "stop", "time", "entry_locked_or_limited", "unknown"),
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.reject(replace(refused, **{field: value}))
        for key in ("proceeds", "dividends", "net_return"):
            changed = replace(refused)
            setattr(changed, key, False)
            self.reject(changed)

    def test_submission_skipping_uncertainty_and_entry_refusal_are_distinct(self):
        day = self.period[0]
        for state, reason in (("unfilled", "reserved"), ("skipped", "open_gap"), ("unresolved", "entry_risk"),
                              ("skipped", "stop"), ("unfilled", "exit_capacity_or_limit"), ("pending", "time"),
                              ("completed", "conditional_open"), ("unresolved", "issuer_notice_exit")):
            with self.subTest(state=state, reason=reason):
                self.reject(economics._Fill("XNAS:A", state, reason, day))
        self.market.edit(1, volume=10)
        capacity = self.fill()
        self.assertEqual((capacity.status, capacity.reason, capacity.quantity), ("unfilled", "entry_capacity", 0))
        self.assertGreater(capacity.proxy_quantity, 0)
        self.assertEqual(capacity.report()["entry_blocker"], "capacity")
        self.reject(replace(capacity, proxy_quantity=0))
        self.reject(replace(capacity, entry_blocker=None))
        self.market.edit(1, volume=0)
        locked = self.fill()
        self.assertEqual(locked.report()["status"], "unresolved")
        self.assertGreater(locked.proxy_quantity, 0)
        self.assertIsNone(locked.entry)
        self.reject(replace(locked, status="unfilled", quantity=0))

    def test_unresolved_exit_can_retain_a_debit_but_never_releases_a_label(self):
        self.market.edit(5, volume=0)
        book = economics._Portfolio(100000)
        blocked, = self.step(book)
        self.assertEqual(blocked.report()["reason"], "exit_capacity_or_limit")
        self.assertGreater(blocked.outlay, 0)
        self.assertIsNone(blocked.exit)
        self.assertIsNone(book.report()["ending_cash"])
        self.assertEqual(book.stats.windows, [None])
        self.reject(replace(blocked, exit_capacity=dict(blocked.exit_capacity, blocked_by=None)))
        self.reject(replace(blocked, exit=Decimal(100)))
        self.reject(replace(blocked, buy_charges=ChargeBill((), Decimal("0.25"))))
        self.reject(replace(blocked, label_available_at=datetime(2025, 1, 1, tzinfo=UTC)))
        self.reject(replace(blocked, status="unfilled", reason="entry_capacity"))

    def test_invalid_plans_never_supply_sales_or_convert_a_preview_to_an_execution(self):
        for changes in ({"status": "NO_TRADE"}, {"reason": "reserved"}, {"reason": "approved"},
                        {"quantity": True}, {"quantity": -1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                economics._fill(self.market, dict(self.plan, **changes), self.signal, self.period, self.terms)

    def test_completed_sale_reconciles_opening_and_sale_shares_prices_bills_and_income(self):
        self.market.actions = [
            {"kind": "split", "ex_date": self.period[1], "factor": 2, "known_before_open": True},
            {"kind": "dividend", "ex_date": self.period[2], "amount": 1, "known_before_open": True,
             "pay_date": self.period[3], "settled": True},
        ]
        for offset in range(2, 6):
            self.market.edit(offset, open=50, high=51, low=49, close=50, volume=50000)
        sale = self.fill()
        self.assertEqual(sale.status, "completed")
        self.assertEqual(sale.exit_capacity["required_shares"], sale.quantity * 2)
        self.assertEqual(Decimal(sale.report()["sale_labels"]["settled_income"]), sale.quantity * 2)
        for change in (
            {"quantity": 1, "proxy_quantity": 1}, {"entry": sale.entry + 1}, {"exit": sale.exit + 1},
            {"exit_capacity": dict(sale.exit_capacity, required_shares=sale.quantity)},
            {"turnover": sale.turnover + 1}, {"outlay": sale.outlay + 1}, {"profit": sale.profit + 1},
            {"_amounts": None}, {"_amounts": sale._amounts._replace(settled_income=Decimal(0))},
            {"status": "unfilled"}, {"reason": "stop"}, {"reason": "issuer_notice_exit",
                                                           "notice_reviewed_on": self.period[-2]},
        ):
            with self.subTest(change=change):
                self.reject(replace(sale, **change))

    def test_valid_same_session_stop_reconciles_rounded_bills_and_original_terms(self):
        self.market.cost_bps = 0
        self.market.charges = {"version": 2, "buy": [], "sell": [],
                               "session": [{"name": "fixed", "fixed": 3, "increment": 1}]}
        self.plan = self.market.capture()["choices"][0]
        self.terms = economics._terms(self.market, None, 100000)
        self.market.edit(1, low=94)
        sale = self.fill()
        self.assertEqual(sale.report()["sale_labels"]["charges"], "3")
        economics._check_fill(sale, self.signal, period=self.period, terms=self.terms, allow_notice=False)
        with self.assertRaises(ValueError):
            economics._check_fill(sale, self.signal, period=self.period, terms=replace(self.terms, multiple=2))
        for change in ({"charge_timing": "separate_sessions"}, {"buy_charges": None},
                       {"sell_charges": sale.buy_charges}, {"sell_charges": ChargeBill((), Decimal(1))}):
            self.reject(replace(sale, **change))

    def test_notice_sales_require_the_authorized_review_schedule(self):
        sale = self.fill(notice_dates={self.period[1]})
        self.assertEqual(sale.report()["reason"], "issuer_notice_exit")
        economics._check_fill(sale, self.signal, period=self.period, terms=self.terms)
        with self.assertRaises(ValueError):
            economics._check_fill(sale, self.signal, period=self.period, terms=self.terms, allow_notice=False)

    def test_failed_validation_precedes_any_portfolio_or_summary_mutation(self):
        original = economics._fill
        for mode in ("shares", "reason", "attempt", "cash", "approval"):
            def corrupt(*args, mode=mode, **kwargs):
                actual = original(*args, **kwargs)
                if mode == "cash":
                    return replace(actual, profit=actual.profit + 1)
                if mode == "approval":
                    return replace(actual, reason="conditional_open")
                return economics._Fill(actual.ticker, "unfilled", "stop" if mode == "reason" else "open_gap",
                                       self.period[-1] if mode == "attempt" else self.period[0],
                                       quantity=int(mode == "shares"), proxy_quantity=0)

            book = economics._Portfolio(100000)
            with self.subTest(mode=mode), patch.object(economics, "_fill", corrupt), self.assertRaises(ValueError):
                self.step(book)
            self.assertEqual(book.stats, economics._Stats())
            self.assertEqual((book.cash, book.marks, book.exposure, book.turnover), (book.initial, [], [], 0))
