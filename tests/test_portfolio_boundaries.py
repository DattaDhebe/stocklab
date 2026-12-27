"""The fifth decision gates funding using actual cash, even at an exact boundary."""

import unittest
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.economics import _Portfolio, _terms, compare_strategies, paper_plan
from stock_pick_lab.funding import _reconcile_windows
from tests.test_economics import Tape


def step(tape, account, index=199):
    return account.step(tape, index, tape.sessions[index + 1:index + 6], tape.rows,
                        _terms(tape, None, int(account.initial)), tape.series, None)


def independent_histories():
    tape = Tape(n=10, names=("A", "B"))
    tape.cost_bps = 0
    for i, row in enumerate(tape.rows):
        tape.edit(-11 - i, row["ticker"], close=101)
        tape.edit(0, row["ticker"], volume=10000)
    return tape


class PortfolioBoundaryTests(unittest.TestCase):
    def test_any_positive_charge_counts_against_exact_cash_entry_and_stop_limits(self):
        for fee, quantity in ((0, 100), (1e-90, 99), (5e-324, 99)):
            with self.subTest(fee=fee):
                tape = Tape()
                tape.cost_bps = fee
                # 100 shares at the 100.50 ceiling consume exactly 10,050 before charges.
                self.assertEqual(paper_plan(tape, "XNAS:A", capital=100500)["quantity"], quantity)
                # Independent fills size at the actual slipped opening of 100.05.
                self.assertEqual(tape.outcome(capital=100050)["quantity"], quantity)
                # Each share risks 100.50 - 95 * 0.9995 before charges.
                tape.rows[0]["stop"] = 95
                self.assertEqual(paper_plan(tape, "XNAS:A", capital=110950)["quantity"], quantity)

    def test_remaining_drawdown_room_accounts_for_charges_even_on_the_last_lot(self):
        for fee, expected in ((0, "completed"), (1e-90, "skipped")):
            tape = Tape()
            tape.cost_bps = fee
            account = _Portfolio(100000)
            # Room for precisely the uncharged stop risk on one share.
            account.cash = Decimal("90004.548")
            fill, = step(tape, account)
            self.assertEqual(fill.status, expected)
            if fee:
                self.assertEqual(fill.reason, "size_below_lot")
                self.assertEqual(account.cash, Decimal("90004.548"))

    def test_entry_limit_includes_a_stop_exactly_ten_percent_below_the_slipped_open(self):
        for stop, reason in ((90.044999999999, "entry_risk"), (90.045, "time"), (90.045000000001, "time")):
            with self.subTest(stop=stop):
                tape = Tape()
                tape.rows[0]["stop"] = stop
                self.assertEqual(tape.outcome()["reason"], reason)
                funded, = step(tape, _Portfolio(100000))
                self.assertEqual(funded.reason, reason)

    def test_retained_cash_and_every_mark_reconcile_before_rounding_even_after_a_rebound(self):
        tape = Tape(n=10)
        tape.cost_bps = 1e-90
        tape.edit(1, low=94)
        tape.edit(10, high=111, close=110)
        account = _Portfolio(100000)
        sales = []
        cash = Fraction(100000)
        for index in (199, 204):
            fill, = step(tape, account, index)
            self.assertEqual(fill.status, "completed")
            sales.append((tape.sessions[index], "A", fill, None))
            cash += Fraction(fill.profit)
            self.assertEqual(Fraction(account.marks[-1].cash), cash)
        _reconcile_windows(account, sales)
        self.assertEqual(len(account.marks), 2)
        self.assertGreater(account.cash, account.initial)
        self.assertEqual(account.peak, account.cash)
        self.assertEqual(account.losses, sales[0][2].profit.copy_abs())
        drawdown = -100 * Fraction(sales[0][2].profit) / 100000
        self.assertEqual(account.report()["max_drawdown_pct"], round(float(drawdown), 6))

    def test_touching_the_floor_halts_future_reservations_only_after_both_protective_sales(self):
        for opening, halted in ((49, True), (48.999999999999, True), (49.000000000001, False)):
            with self.subTest(opening=opening):
                tape = independent_histories()
                for row in tape.rows:
                    tape.edit(2, row["ticker"], open=opening, low=48, close=49, high=50)
                # 200 shares lose 51.0745 each at an opening of 49, precisely 10% in total.
                account = _Portfolio(102149)
                with localcontext(prec=6, rounding=ROUND_DOWN) as ctx:
                    ctx.traps[Inexact] = True
                    # A caller can already have sticky flags from earlier work.
                    ctx.clear_flags()
                    ctx.flags[Inexact] = opening == 49
                    original_flags = ctx.flags.copy()
                    first = step(tape, account)
                    second = step(tape, account, 204)
                    self.assertEqual(ctx.flags.copy(), original_flags)
                self.assertEqual([(s.reason, s.quantity) for s in first], [("stop", 100)] * 2)
                self.assertEqual(account.block, "drawdown_limit" if halted else None)
                self.assertEqual([s.reason for s in second], ["drawdown_limit" if halted else "size_below_lot"] * 2)
                self.assertEqual(account.marks[0].cash, account.marks[1].cash)
                if halted:
                    self.assertEqual(account.first_halt["assessed_on"], str(tape.sessions[204]))

    def test_missing_mark_halts_reinvestment_but_keeps_a_verified_protective_sale(self):
        tape = independent_histories()
        tape.edit(1, "XNAS:A", low=94)
        del tape.series["XNAS:B"][tape.sessions[201]]
        account = _Portfolio(102149)
        sale, unresolved = step(tape, account)
        self.assertEqual((sale.status, sale.reason), ("completed", "stop"))
        self.assertLess(sale.profit, 0)
        self.assertEqual((unresolved.status, unresolved.reason), ("unresolved", "missing_session"))
        self.assertEqual([f.reason for f in step(tape, account, 204)], ["unknown_exposure"] * 2)
        self.assertEqual([m.cash for m in account.marks], [None, None])
        self.assertEqual(account.report()["completed"], 1)
        self.assertIsNone(account.report()["ending_cash"])
        _reconcile_windows(account, [(tape.sessions[199], "A", sale, None)])

    def test_payment_after_the_fifth_decision_cannot_be_reused_in_an_earlier_cash_window(self):
        for paid, funded in ((204, True), (205, False)):
            with self.subTest(paid=paid):
                tape = Tape(n=10)
                tape.actions.append({"kind": "dividend", "amount": 4, "known_before_open": True,
                                     "ex_date": tape.sessions[201], "pay_date": tape.sessions[paid],
                                     "settled": True})
                report = compare_strategies(tape)["normal"]
                # The later evaluation can grade the independent label either way.
                self.assertEqual(report["top_1"]["completed"], 2)
                cash = report["shared_cash"]
                if funded:
                    self.assertEqual(cash["completed"], 2)
                    self.assertAlmostEqual(cash["ending_cash"], 100000 + 99 * (4 - 2 * .3))
                else:
                    self.assertIsNone(cash["ending_cash"])
                    self.assertIsNone(cash["max_drawdown_pct"])
                    self.assertEqual(cash["outcomes"], {"dividend_unresolved": 1, "unknown_exposure": 1})
