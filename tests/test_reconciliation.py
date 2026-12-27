"""Cash and price signs must agree with the original decimal records."""

import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import collection, economics
from stock_pick_lab.data import read_bars
from stock_pick_lab.evidence import load_evidence
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_funding import audit, book, market_for


class ReconciliationTests(unittest.TestCase):
    def test_prices_must_round_trip_before_comparison_or_collection(self):
        with TemporaryDirectory() as folder:
            csv = Path(folder, "sample.csv")
            header = "date,exchange,symbol,open,high,low,close,volume\n"
            row = "2025-01-02,XNAS,A,100,101,99,100.000000000000001,20\n"
            csv.write_text(header + row)
            with self.assertRaisesRegex(ValueError, "precision"):
                read_bars(csv)
            csv.write_text(header + row.replace("100.000000000000001", "1.0000000000e+02"))
            self.assertEqual(read_bars(csv)[0].close, 100)
            evidence = Path(folder, "evidence.json")
            data = fixture()
            data["cost_bps"] = 11.25
            text = json.dumps(data).replace('"cost_bps": 11.25', '"cost_bps": 11.2500000000000001')
            evidence.write_text(text)
            with self.assertRaisesRegex(ValueError, "precision"):
                load_evidence(evidence, date.fromisoformat(data["sessions"][-1]["date"]))
            with self.assertRaisesRegex(ValueError, "precision"):
                collection._read(evidence)

    def test_wins_use_the_sign_of_profit_before_fractional_returns_are_rounded(self):
        stats = economics._Stats()
        fill = economics._Fill("XNAS:A", "completed", "time", date(2025, 1, 7), 1,
                               Decimal(100), Decimal(101), Decimal(100), Decimal("5e-324"))
        stats.add([fill], 1)
        self.assertEqual(stats.wins, 1)
        self.assertEqual(stats.hit_rates, [1])

    def test_initial_capital_is_a_permanent_lower_bound_on_the_peak(self):
        tape = Tape()
        account = economics._Portfolio(100000)
        account.cash = account.peak = Decimal(85000)
        with self.assertRaisesRegex(ValueError, "capital"):
            account.step(tape, 199, tape.sessions[200:], tape.rows, economics._terms(tape, None, 100000),
                         tape.series, None)
        self.assertEqual(account.marks, [])

    def test_understated_or_oversized_reserves_cannot_fund_a_position(self):
        tape = Tape()
        sizing = economics._size
        for field in ("planned_stop_loss", "reserved", "quantity"):
            def disputed(*args, field=field):
                result = sizing(*args)
                result[field] = result[field] * 10 if field == "quantity" else result[field] - Decimal(".01")
                return result

            account = economics._Portfolio(100000)
            with (self.subTest(field=field), patch.object(economics, "_size", disputed),
                  self.assertRaisesRegex(ValueError, "reservation")):
                account.step(tape, 199, tape.sessions[200:], tape.rows, economics._terms(tape, None, 100000),
                             tape.series, None)
            self.assertEqual(account.cash, account.initial)
            self.assertEqual(account.marks, [])

    def test_a_later_receipt_cannot_change_an_earlier_closed_window(self):
        market = market_for(fixture(count=210))
        schedule = book(market, 199, 204)
        simulate = economics._Portfolio.step
        for mode in ("shift", "outcome", "omit"):
            def simulate_changed(account, *args, mode=mode):
                fills = simulate(account, *args)
                if fills and fills[0].status == "completed":
                    sale = fills[0]
                    if mode == "omit":
                        fills[0] = economics._Fill(sale.ticker, "unfilled", "open_gap", sale.day)
                    else:
                        # Shift cancels exactly on the second date, so a check of the final sum alone misses it.
                        shift = Decimal("0.01") if len(account.marks) == 1 else Decimal("-0.01")
                        profit = -sale.profit if mode == "outcome" else sale.profit + shift
                        fills[0] = replace(sale, profit=profit, gross_pnl=None)
                return fills
            with (self.subTest(mode=mode), patch.object(economics._Portfolio, "step", simulate_changed),
                  self.assertRaisesRegex(ValueError, "reconcile")):
                audit(market, schedule)
