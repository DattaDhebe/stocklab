"""A quote, a submitted order and a completed sale are different observations."""

import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from stock_pick_lab import economics
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_economics import Tape
from tests.test_evidence import fixture


class DecisionReceiptTests(unittest.TestCase):
    def test_late_inputs_only_change_independent_grades_on_the_fifth_day(self):
        reasons = {"price": "missing_session", "review": "actions_unknown", "revision": "time",
                   "settlement": "dividend_unresolved"}
        for kind, reason in reasons.items():
            with self.subTest(kind=kind):
                data = fixture(count=206)
                sessions = data["sessions"]
                end = date.fromisoformat(sessions[204]["date"])
                decision = datetime.fromisoformat(sessions[204]["decision"])
                late = decision + timedelta(microseconds=1)
                if kind == "price":
                    data["bars"][2 * 204]["received_at"] = late.isoformat()
                elif kind == "review":
                    sessions[202]["actions_reviewed_at"] = late.isoformat()
                elif kind == "revision":
                    data["bars"].append(dict(data["bars"][2 * 200], revision=1, low=116,
                                             received_at=late.isoformat()))
                else:
                    data["actions"].append({
                        "ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": .1,
                        "known_at": sessions[200]["decision"], "ex_date": sessions[201]["date"],
                        "pay_date": end.isoformat(), "settled_at": late.isoformat(),
                    })
                source = _Manifest(data)
                original = Evidence(source, end, decision).market()
                current = Evidence(source, end, late).market()
                extended = Evidence(source, date.fromisoformat(sessions[205]["date"]), None).market()
                choices = economics.capture_choices(original, index=199)
                outcome, = economics.evaluate_choices(current, choices)["outcomes"]
                self.assertEqual(outcome["status"], "completed")
                self.assertEqual(datetime.fromisoformat(outcome["label_available_at"]), late)
                before, after, tomorrow = map(economics.compare_strategies, (original, current, extended))
                for cost in ("normal", "doubled"):
                    frozen = before[cost]["shared_cash"]
                    self.assertEqual(frozen["outcomes"], {reason: 1})
                    self.assertEqual(frozen, tomorrow[cost]["shared_cash"])
                    self.assertEqual(frozen, after[cost]["shared_cash"])
                    self.assertEqual(after[cost]["top_1"], tomorrow[cost]["top_1"])


class FillIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tape = Tape()
        self.signal = self.tape.sessions[199]
        self.period = self.tape.sessions[200:]
        self.tape.edit(5, close=101)
        self.terms = economics._terms(self.tape, None, 100000)
        self.plan = self.tape.capture()["choices"][0]
        self.sale = self.fill()
        self.assertEqual(self.sale.status, "completed")
        self.assertGreater(self.sale.profit, 0)

    def fill(self, **options):
        return economics._fill(self.tape, self.plan, self.signal, self.period, self.terms, **options)

    def test_no_copied_cash_or_labels_on_failed_attempts(self):
        for state in ("unfilled", "unresolved", "skipped"):
            failed = replace(self.sale, status=state, reason="entry_capacity", entry_blocker="capacity")
            with self.subTest(status=state):
                stats = economics._Stats()
                with self.assertRaises(ValueError):
                    stats.add([self.sale, failed], 2)
                self.assertEqual(stats, economics._Stats())
                for field in ("profit", "gross_pnl", "sale_above_entry"):
                    row = economics._Fill(self.sale.ticker, state, "not_executed", self.period[0])
                    setattr(row, field, getattr(self.sale, field))
                    with self.assertRaises(ValueError):
                        economics._Stats().add([row], 1)

    def test_completed_labels_cannot_override_execution_evidence(self):
        capacity = self.sale.exit_capacity
        for change in ({"reason": "entry_capacity"}, {"reason": "exit_capacity_or_limit"},
                       {"entry_blocker": "capacity"}, {"proxy_quantity": 0},
                       {"exit_capacity": dict(capacity, blocked_by="locked")},
                       {"exit_capacity": dict(capacity, available_shares=0)},
                       {"exit_capacity": dict(capacity, reported_volume=0)},
                       {"exit_capacity": dict(capacity, earlier_shares=-1)},
                       {"quantity": 0}, {"entry": None}, {"exit": None}, {"outlay": Decimal(0)},
                       {"profit": None}, {"profit": Decimal("NaN")}, {"gross_pnl": Decimal(-1)},
                       {"sale_above_entry": 1}, {"notice_reviewed_on": self.period[1]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                economics._Stats().add([replace(self.sale, **change)], 1)

    def test_funded_cash_and_counts_are_unchanged_on_invalid_batches(self):
        for change in ({"ticker": "XNAS:B"}, {"day": self.signal}, {"day": self.period[-2]},
                       {"status": "skipped", "reason": "issuer_notice"},
                       {"reason": "issuer_notice_exit", "notice_reviewed_on": self.period[-2]},
                       {"reason": "issuer_notice_exit", "notice_reviewed_on": self.period[1]}):
            book = economics._Portfolio(100000)
            with self.subTest(change=change), patch.object(economics, "_fill", return_value=replace(
                    self.sale, **change)), self.assertRaises(ValueError):
                book.step(self.tape, 199, self.period, self.tape.rows, self.terms, self.tape.series, None)
            self.assertEqual(book.cash, book.initial)
            self.assertEqual(book.stats, economics._Stats())
            self.assertEqual(book.marks, [])

    def test_deferred_notice_requires_an_earlier_review_and_real_next_open(self):
        sale = self.fill(notice_dates={self.period[1]})
        self.assertEqual(sale.reason, "issuer_notice_exit")
        self.assertEqual(sale.day, self.period[2])
        economics._check_fill(sale, self.signal, period=self.period)
        for day in (None, self.signal, self.period[0], sale.day, self.period[-1]):
            with self.subTest(day=day), self.assertRaises(ValueError):
                economics._check_fill(replace(sale, notice_reviewed_on=day), self.signal, period=self.period)
        self.tape.edit(3, volume=0)
        failed = self.fill(notice_dates={self.period[1]})
        self.assertEqual(failed.status, "unresolved")
        self.assertIsNone(failed.exit)
        self.assertIsNone(failed.profit)
        stats = economics._Stats()
        stats.add([failed], 1)
        self.assertEqual(stats.windows, [None])

    def test_real_same_session_stop_and_equal_prices_remain_valid(self):
        self.tape.edit(1, low=95)
        stop = self.fill()
        self.assertEqual(stop.day, self.period[0])
        self.assertEqual(stop.reason, "stop")
        economics._check_fill(stop, self.signal, period=self.period)
        flat = economics._Fill(stop.ticker, "completed", "time", self.period[-1], 1,
                               entry=Decimal(100), exit=Decimal(100), outlay=Decimal(100), profit=Decimal(0))
        stats = economics._Stats()
        stats.add(iter([stop, flat]), 2)
        self.assertEqual(stats.states["completed"], 2)
        self.assertEqual(stats.wins, 0)

    def test_copied_wrong_session_or_listing_bars_cannot_settle(self):
        key = self.sale.ticker
        for offset in (1, 3, 5):
            for wrong in ({"date": self.signal}, {"symbol": "B"}, {"exchange": "XLON"}):
                tape = Tape()
                tape.edit(offset, **wrong)
                with self.subTest(offset=offset, wrong=wrong):
                    row = tape.outcome()
                    self.assertEqual(row["status"], "unresolved")
                    self.assertEqual(row["ticker"], key)
                    self.assertIsNone(row["net_pct"])
                    self.assertIsNone(row["sale_above_entry"])
                    self.assertIsNone(row["exit"])
        # After a completed stop, later prices are irrelevant to that sale.
        self.tape.edit(1, low=95)
        self.tape.edit(2, symbol="B")
        self.assertEqual(self.fill().reason, "stop")

    def test_wrong_session_or_key_cannot_supply_a_benchmark_or_prior_volume(self):
        for change in ({"date": self.signal}, {"symbol": "OTHER"}, {"exchange": "XLON"}):
            tape = Tape()
            tape.edit(2, tape.benchmark, **change)
            with self.subTest(change=change):
                self.assertIsNone(self.terms.benchmark_return(tape, self.period))
        self.tape.edit(0, symbol="OTHER")
        with self.assertRaises(ValueError):
            self.tape.capture()
