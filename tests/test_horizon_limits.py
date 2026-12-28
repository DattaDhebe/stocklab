"""Use the billed ledger amounts at the drawdown and reservation boundaries."""

import unittest
from decimal import Decimal as D
from fractions import Fraction

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from tests.test_horizon_allocation import holding, market, offer, plans
from tests.test_horizon_sale import action, bar, history, inputs


class HorizonLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = market()

    def test_halt_before_the_first_close_does_not_count_initial_cash_as_a_mark(self):
        terms = _terms(self.view, None, 100000, 1)
        book = Account(D(100000), terms, "rank", False, {}, "original", 0)
        book.stop(self.view.as_of, "costs_unknown")
        book.close(self.view)
        report = book.report(self.view.as_of, None)
        self.assertIsNone(report["max_drawdown_pct"])
        self.assertEqual(report["observed_drawdown"], {
            "closes": 0, "through": None, "max_drawdown_pct": None, "worst_date": None,
        })

    def test_unrounded_peak_to_close_loss_controls_suspension_and_comparisons(self):
        # The account ledger includes recurring sale proceeds and proportional
        # fees. Simulate its carried cash with digits beyond the display and
        # the ordinary 80-significant-digit calculation context.
        terms = _terms(self.view, None, 100000, 1)
        with research_arithmetic():
            for peak, cash in (
                ("100000", "90000." + "0" * 85 + "1"),
                ("100000", "90000"),
                ("100000." + "1" * 85, "90000.0" + "9" * 84),
            ):
                with self.subTest(peak=peak, cash=cash):
                    account = Account(D(100000), terms, "rank", False, {}, "original", 0)
                    account.peak, account.cash = D(peak), D(cash)
                    account.close(self.view)
                    loss = 1 - Fraction(cash) / Fraction(peak)
                    self.assertIs(account.suspended, loss >= Fraction(1, 10))
                    self.assertEqual(account.drawdown, loss)

    def test_the_last_share_may_exactly_use_the_budget_but_never_exceed_it(self):
        for policy in ("rank", "skip", "optimize"):
            for equity, shares in (("90003.5484" + "9" * 85, 0), ("90003.5485", 1),
                                   ("90003.5485" + "0" * 85 + "1", 1)):
                with self.subTest(allocation=policy, equity=equity):
                    plan, = plans(self.view, [offer()], cash=equity, equity=equity, allocation=policy)
                    self.assertEqual(plan["quantity"], shares)
                    if shares:
                        self.assertLessEqual(Fraction(plan["planned_stop_loss"]), Fraction(equity) - 90000)
                    else:
                        self.assertEqual(plan["reason"], "size_below_lot")

    def test_a_residual_share_must_fit_every_outstanding_obligation(self):
        # One share reserves 100.50 cash and 3.5485 loss. A difference that
        # disappears on the display still consumes the remaining headroom.
        for key, base, other in (("risk", "996.4515", {}), ("exposure", "19899.5", {}),
                                 ("exposure", "9899.5", {"sector": "A"})):
            for extra, shares in (("", 1), ("0" * 85 + "1", 0)):
                with self.subTest(cap=base, extra=bool(extra)):
                    held = holding(**{key: base + extra}, **other)
                    plan, = plans(self.view, [offer()], [held])
                    self.assertEqual(plan["quantity"], shares)

    def test_rebound_cannot_clear_suspension_or_block_an_existing_sale(self):
        data = history(cost_bps=0)
        # One reserved share. The high print sets a peak but the entry used
        # all of that day's capacity. The next two retries are blocked too.
        bar(data, 0, volume=100)
        bar(data, 1, open=100, high=10100, low=99, close=10100, volume=100)
        action(data, 2, kind="dividend", amount=1, pay_date=data["sessions"][201]["date"],
               settled_at=data["sessions"][201]["close"])
        bar(data, 2, open=99, high=100, low=98, close=99, volume=10)
        bar(data, 3, open=99, high=106, low=98, close=104, volume=10)
        bar(data, 4, open=104, high=106, low=100, close=101)
        view, row, _, period, terms, _, levels = inputs(data)
        row.update(rank=1, original="kept", score="kept", levels=levels, expected_gross=.1)
        book = Account(D("90000.05"), terms, "rank", False, {}, "original", 10)
        signal = view.at(199).market()
        book.close(signal)
        book.reserve(signal, [row], period, {})
        book.close(view.at(200).market())
        self.assertEqual(book.peak, 100000)
        self.assertFalse(book.suspended)
        for i, equity in ((201, 90000), (202, 90005), (203, D("90004.948"))):
            today = view.at(i).market()
            book.close(today)
            self.assertTrue(book.suspended)
            self.assertIsNone(book.halt)
            self.assertEqual(book.equity, equity)
            self.assertEqual(book.cash, 89900 if i < 203 else equity)
            book.reserve(today, [row], period, {})
        report = book.report(today.as_of, None)
        self.assertEqual(report["max_drawdown_pct"], 10)
        self.assertEqual(report["observed_drawdown"], {
            "closes": 5, "through": str(today.as_of), "worst_date": data["sessions"][201]["date"],
            "max_drawdown_pct": 10,
        })
        self.assertEqual(report["reasons"], {"drawdown_limit": 3})
        self.assertEqual(report["sales"]["exit_counts"], {"target_retry": 1})
        self.assertEqual(book.sales[0]["net_pnl"], D("4.898"))
        self.assertEqual(book.cash, book.initial + book.sales[0]["net_pnl"])
