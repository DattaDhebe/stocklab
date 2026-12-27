"""Synthetic complete funded ledgers for independent omission accounting."""

import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from decimal import Inexact, localcontext
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.omission_metrics import effect, quarter, summarize

END = date(2025, 6, 30)
START = date(2024, 12, 31)


def sale(offset, name, net, *, issuer=None, rank=1, qty=10, charge="1"):
    signal = START + timedelta(days=offset)
    with localcontext(prec=200):
        profit, costs = D(net), D(charge)
        gross = profit + costs
        return {
            "signal_date": str(signal), "issuer": issuer or name, "ticker": "XTEST:" + name, "rank": rank,
            "entry_day": str(signal + timedelta(days=1)), "day": str(signal + timedelta(days=4)),
            "entry": 100., "exit": float(D(100) + gross / qty), "quantity": qty, "exit_quantity": qty,
            "reason": "time", "net_pnl": profit, "net_return": profit / (100 * qty),
            "charges": costs, "gross_pnl": gross, "sale_rise": gross > 0,
        }


def book(sales=(), skipped=(), drawdown=Fraction(1, 100)):
    terms = _terms(SimpleNamespace(), 100, 100000)
    b = Account(D(100000), terms, "rank", False, {}, "spaced", 0, track=True)
    b.last, b.days = END, 128
    b.drawdown = drawdown
    b.reserved, b.considered = len(sales), len(sales) + len(skipped)
    with localcontext(prec=200):
        for trade in sales:
            b.sales.append(dict(trade))
            b.price_returns.append(trade["gross_pnl"] / (100 * trade["quantity"]))
            b.cash += trade["net_pnl"]
            b._event(date.fromisoformat(trade["day"]), trade, trade["reason"], status="completed",
                     signal_date=trade["signal_date"], quantity=trade["quantity"], net=str(trade["net_pnl"]))
    b.equity = b.cash
    b.peak = max(b.cash, b.initial)
    for row, reason in skipped:
        status = "unfilled" if reason == "opening_gap" else "skipped"
        b._event(date.fromisoformat(row["signal_date"]), row, reason, status=status)
        b.reasons[reason] += 1
        b.unfilled += status == "unfilled"
        b.reserved += status == "unfilled"
    return b


class OmissionTests(unittest.TestCase):
    def test_issuer_across_ticker_change_reconciles_all_other_funded_differences(self):
        old = sale(0, "OLD", "8", issuer="ONE")
        new = sale(9, "NEW", "-2", issuer="ONE")
        lost = sale(21, "LOST", "-1")
        added = sale(29, "ADDED", "-5")
        full = sale(40, "PART", "2", charge="1")
        smaller = sale(40, "PART", "0.75", qty=5, charge=".75")
        flat = sale(50, "FLAT", "0")
        control = book([old, new, lost, full, flat], [(added, "correlation_limit")])
        trial = book([added, smaller, flat], [(old, "omitted_issuer"), (new, "omitted_issuer"),
                                             (lost, "opening_gap")], drawdown=Fraction(1, 40))
        result = effect(control, trial, issuer="ONE")
        self.assertEqual((result["kind"], result["omitted"]), ("issuer", "ONE"))
        self.assertEqual([result[k] for k in ("control_net", "removed_net", "subtraction_net",
                                             "replay_net", "other_net_change", "net_change")],
                         ["7", "6", "1", "-4.25", "-5.25", "-11.25"])
        self.assertEqual([result[k] for k in ("removed", "additional", "lost", "resized", "unchanged")],
                         [2, 1, 1, 1, 1])
        self.assertEqual([result[k] for k in ("additional_net", "lost_net", "resized_net_change")],
                         ["-5", "-1", "-1.25"])
        self.assertEqual([result[k] for k in ("completed", "wins", "losses", "breakeven", "sale_rises")],
                         [3, 1, 1, 1, 2])
        self.assertTrue(result["reconciled"] and result["positive_to_nonpositive"])
        self.assertEqual(result["drawdown_change_pp"], 1.5)
        json.dumps(result, allow_nan=False)

    def test_signal_quarter_ignores_later_opening_and_preserves_quiet_periods(self):
        carry, spring = sale(0, "PREV", "6"), sale(3, "NEW", "4")
        control = book([carry, spring])
        trial = book([carry], [(spring, "omitted_quarter")])
        self.assertEqual(quarter(START), "2024-Q4")
        self.assertEqual(quarter(START + timedelta(days=1)), "2025-Q1")
        self.assertEqual(quarter(date(1, 4, 1)), "0001-Q2")
        result = effect(control, trial, quarter_id="2025-Q1")
        self.assertEqual((result["removed_net"], result["replay_net"], result["unchanged"]), ("4", "6", 1))
        idle = effect(control, book([carry, spring]), quarter_id="2025-Q2")
        self.assertEqual((idle["removed"], idle["net_change"]), (0, "0"))
        summary = summarize([idle, result])
        self.assertEqual((summary["kind"], summary["cases"], summary["weakest"]), ("quarter", 2, "2025-Q1"))
        self.assertEqual((summary["min_net"], summary["max_net"]), ("6", "10"))
        self.assertEqual(summary["other_net_changed"], 0)
        for bad in (datetime(2025, 1, 1), "2025-01-01", True, None):
            with self.assertRaises(ValueError):
                quarter(bad)

    def test_unpurchased_issuer_can_free_a_slot_and_reverse_the_sign(self):
        first = sale(0, "NOFILL", "0")
        second = sale(0, "NEXT", "-3", rank=2)
        winner = sale(18, "BASE", "2")
        control = book([winner], [(first, "cost_hurdle"), (second, "correlation_limit")])
        freed = book([second, winner], [(first, "omitted_issuer")])
        changed = effect(control, freed, issuer="NOFILL")
        self.assertEqual((changed["removed_net"], changed["additional_net"], changed["net_change"]),
                         ("0", "-3", "-3"))
        self.assertTrue(changed["positive_to_nonpositive"])
        cash = book([], [(winner, "omitted_issuer"), (first, "cost_hurdle"), (second, "correlation_limit")],
                    drawdown=Fraction())
        empty = effect(control, cash, issuer="BASE")
        self.assertIsNone(empty["net_win_rate_pct"])
        report = summarize([changed, empty])
        self.assertEqual([report[k] for k in ("nonpositive", "positive_to_nonpositive", "subtraction_nonpositive",
                                             "sign_changes", "other_net_changed")], [2, 2, 1, 1, 1])
        self.assertEqual((report["min_drawdown_change_pp"], report["max_drawdown_change_pp"]), (-1., 0.))
        self.assertEqual(summarize([empty, changed]), report)

    def test_tiny_residual_and_drawdown_change_survive_display_ties(self):
        loss = sale(0, "A", "-1e-90", charge="1e-91")
        base = sale(12, "B", "4")
        control = book([loss, base])
        omitted = book([base], [(loss, "omitted_issuer")], drawdown=control.drawdown + Fraction(1, 10**95))
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            result = effect(control, omitted, issuer="A")
            self.assertEqual(result["net_change"], "0." + "0" * 89 + "1")
            self.assertEqual(result["control_drawdown_pct"], result["replay_drawdown_pct"])
            self.assertTrue(result["deeper_drawdown"])
            self.assertEqual(summarize([result])["deeper_drawdown"], 1)

    def test_idle_account_and_empty_summary_do_not_imply_a_positive_sample(self):
        cash = book(drawdown=Fraction())
        result = effect(cash, book(drawdown=Fraction()), quarter_id="2025-Q2")
        self.assertEqual(result["replay_net"], "0")
        self.assertEqual(result["completed"], 0)
        self.assertFalse(result["positive_to_nonpositive"])
        self.assertIsNone(result["net_win_rate_pct"])
        report = summarize([])
        self.assertEqual(report["cases"], 0)
        self.assertTrue(all(report[k] is None for k in ("min_net", "max_net", "weakest", "max_drawdown_pct")))
        json.dumps(report, allow_nan=False)

    def test_unexplained_changes_and_unsettled_books_are_refused(self):
        removed, shared = sale(0, "A", "1"), sale(9, "B", "2")
        control = book([removed, shared])
        for changed in (dict(shared, entry=99.), dict(shared, rank=2), dict(shared, reason="stop"),
                        dict(shared, ticker="XTEST:C"), sale(9, "B", "3"), dict(shared, charges=D(0)),
                        dict(shared, quantity=5, entry_day="2025-01-12")):
            with self.subTest(row=changed), self.assertRaises(ValueError):
                effect(control, book([changed], [(removed, "omitted_issuer")]), issuer="A")
        for field, invalid in (("last", None), ("last", date(2025, 6, 29)), ("halt", {"reason": "gap"}),
                               ("lots", [object()]), ("cash", D(1)), ("reasons", {}), ("unfilled", 1),
                               ("reserved", True), ("considered", 4), ("trail", None), ("price_returns", []),
                               ("initial", D(1000)), ("terms", _terms(SimpleNamespace(), 100, 100000, 2))):
            trial = book([shared], [(removed, "omitted_issuer")])
            setattr(trial, field, invalid)
            with self.subTest(field=field), self.assertRaises(ValueError):
                effect(control, trial, issuer="A")

    def test_omission_cannot_change_an_earlier_trade_or_override_a_notice(self):
        early, late = sale(0, "FIRST", "1"), sale(18, "LATER", "3")
        control = book([early, late])
        omitted = [(late, "omitted_issuer")]
        for trial in (book([], [*omitted, (early, "budget_limit")]),
                      book([sale(0, "FIRST", "2", qty=20)], omitted)):
            with self.assertRaises(ValueError):
                effect(control, trial, issuer="LATER")
        blocked = book([early], [(late, "issuer_notice")])
        with self.assertRaises(ValueError):
            effect(blocked, book([early], omitted), issuer="LATER")
        with self.assertRaises(ValueError):
            effect(blocked, book([early], [(late, "issuer_notice")], Fraction(1, 20)), quarter_id="2025-Q2")

    def test_smaller_lot_can_reach_a_target_earlier_but_cannot_change_its_price_on_the_same_exit(self):
        first, large = sale(0, "FIRST", "1"), sale(18, "LATER", "3")
        large.update(reason="target_retry")
        control = book([first, large])
        smaller = sale(18, "LATER", "2", qty=5)
        omitted = [(first, "omitted_issuer")]
        with self.assertRaises(ValueError):
            effect(control, book([smaller], omitted), issuer="FIRST")
        smaller.update(reason="target", day=smaller["entry_day"])
        result = effect(control, book([smaller], omitted), issuer="FIRST")
        self.assertEqual((result["resized"], result["resized_net_change"]), (1, "-1"))

    def test_reconciliation_accepts_fully_simulated_account_receipts(self):
        from tests.test_evidence import fixture
        from tests.test_horizon_funding import market, offer

        view = market(fixture(count=268))
        row = dict(offer(view, 252), spaced="kept")
        for multiple in (1, 2):
            terms = _terms(view, None, 100000, multiple)
            control, trial = [Account(D(100000), terms, "rank", False, {}, "spaced", 0, track=True,
                                      omission=filter_) for filter_ in (None, lambda *_: "omitted_issuer")]
            for i in range(252, 268):
                day = view.at(i).market()
                for ledger in (control, trial):
                    ledger.close(day)
                    if i == 252:
                        ledger.reserve(day, [row], view.sessions[253:], {})
            result = effect(control, trial, issuer=row["issuer"])
            self.assertEqual(result["removed"], 1)
            self.assertEqual(result["control_ledger_id"], control.report(view.as_of, None)["ledger_id"])
            self.assertEqual(Fraction(result["removed_net"]), Fraction(control.sales[0]["net_pnl"]))
            self.assertEqual(result["other_net_change"], "0")

    def test_validate_filter_membership_and_summary_homogeneity(self):
        row = sale(0, "A", "1")
        control = book([row])
        omitted = book([], [(row, "omitted_issuer")], drawdown=Fraction())
        first = effect(control, omitted, issuer="A")
        second = effect(control, book([], [(row, "omitted_quarter")], drawdown=Fraction()), quarter_id="2024-Q4")
        for opts in ({}, {"issuer": ""}, {"quarter_id": "2025-Q0"}, {"quarter_id": "0000-Q2"},
                     {"issuer": "A", "quarter_id": "2024-Q4"}, {"issuer": "B"}):
            with self.assertRaises(ValueError):
                effect(control, omitted, **opts)
        with self.assertRaises(ValueError):
            effect(control, control, issuer="A")
        for mixed in ([first, first], [first, second], [dict(first, replay_net="100")],
                      [dict(first, removed=0)], [dict(first, reconciled=False)],
                      [dict(first, deeper_drawdown=True)], [dict(first, net_win_rate_pct=100)]):
            with self.assertRaises(ValueError):
                summarize(mixed)
