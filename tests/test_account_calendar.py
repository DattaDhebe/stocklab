"""Calendar contributions use the original dated ledger at full cash precision."""

import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from stock_pick_lab.account_calendar import AccountCalendar, checked_calendar
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.start = Decimal(1000)
        self.history = AccountCalendar(self.start)
        self.book = SimpleNamespace(initial=self.start, sales=[], cash=self.start, equity=self.start,
                                    peak=self.start, lots=[], last=None)

    def close(self, day, net=None):
        self.book.last = day
        if net is not None:
            self.book.sales.append({"day": str(day), "entry_day": str(day), "net_pnl": net,
                                    "sale_rise": net > 0, "charges": Decimal(0)})
            self.book.cash += net
            self.book.equity = self.book.cash
            self.book.peak = max(self.book.peak, self.book.equity)
        self.history.observe(day, self.book)

    def test_positive_quarter_uses_exact_net_and_sales_instead_of_rounded_display(self):
        self.close(date(2024, 1, 2))
        self.close(date(2024, 3, 27), Decimal(2))
        self.close(date(2024, 4, 3), Decimal("2.00000000000000001"))
        self.close(date(2024, 6, 17), Decimal(0))
        self.close(date(2024, 9, 23), Decimal("-2.00000000000000002"))
        row = self.history.report(complete=True, ledger_id="a" * 64)
        self.assertEqual(row["best_quarter"], {"quarter": "2024-Q2", "completed": 2, "net_pnl": 2.})
        self.assertEqual(row["net_without_best_quarter"], -2e-17)
        self.assertEqual(row["years"][0]["wins"], 2)
        self.assertEqual(row["years"][0]["breakeven"], 1)
        self.assertEqual(row["years"][0]["losses"], 1)

    def test_peak_persists_and_a_tied_best_quarter_uses_earliest_period(self):
        self.close(date(2024, 12, 24))
        self.close(date(2024, 12, 26), Decimal(100))
        self.close(date(2024, 12, 31), Decimal(-10))
        self.close(date(2025, 1, 2), Decimal(-100))
        self.close(date(2025, 4, 1), Decimal(90))
        row = self.history.report(complete=True, ledger_id="a" * 64)
        self.assertEqual(row["years"][1]["max_drawdown_pct"], 10.)
        self.assertEqual(row["years"][1]["opening_equity"], 1090)
        self.assertEqual(row["best_quarter"]["quarter"], "2024-Q4")
        self.assertEqual(row["profitable_years"], 1)
        partial = self.history.report(complete=False, ledger_id="b" * 64)
        self.assertIsNone(partial["best_quarter"])
        self.assertIsNone(partial["net_without_best_quarter"])

    def test_contributions_reject_duplicate_dates_or_unexplained_cash(self):
        self.close(date(2024, 12, 24))
        with self.assertRaises(ValueError):
            self.close(date(2024, 12, 24))
        self.book.cash = self.book.equity = Decimal(999)
        with self.assertRaises(ValueError):
            self.close(date(2024, 12, 25))

    def test_display_does_not_accept_cross_account_or_mutated_years(self):
        tape = market(fixture(count=270))
        result = compare(tape, {252: [offer(tape, 252)]})
        normal, doubled = [case["original"] for case in result["scenarios"]]
        self.assertEqual(checked_calendar(normal), normal["calendar"])
        bad = deepcopy(normal)
        bad["calendar"]["years"][0]["charges"] = True
        with self.assertRaises(ValueError):
            checked_calendar(bad)
        with self.assertRaises(ValueError):
            checked_calendar(dict(normal, calendar=doubled["calendar"]))
        for key in ("wins", "net_pnl", "charges"):
            changed = {**normal["sales"], key: normal["sales"][key] + 1}
            with self.subTest(key=key), self.assertRaises(ValueError):
                checked_calendar(dict(normal, sales=changed))
