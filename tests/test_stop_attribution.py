"""Matched account arithmetic on synthetic sales with separate signal and sale dates."""

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.economics import (
    _cash_arithmetic,
    _common_horizon,
    _Fill,
    _Portfolio,
    _terms,
    _WindowMark,
)
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.profit_metrics import reconcile_sales, sales_report
from stock_pick_lab.stop_attribution import attribute_accounts
from tests.test_evidence import fixture


def signal(index):
    return date(2024, 12, 23) + timedelta(days=5 * index)


def sale(index, symbol, net, *, gross=None, qty=10, price=101, delay=5, score=.6, issuer=None):
    day = signal(index)
    fill = _Fill(f"XNAS:{symbol}", "completed", "time" if delay == 5 else "stop",
                 day + timedelta(days=delay), quantity=qty, entry=Decimal(100), exit=Decimal(price),
                 outlay=Decimal(100 * qty), profit=Decimal(net),
                 gross_pnl=Decimal(gross) if gross is not None else None)
    return day, issuer or symbol, fill, {"profit_probability": score, "sale_rise_probability": score}


@_cash_arithmetic()
def book(sales, windows=2, missing_from=None):
    result = _Portfolio(100000)
    wins = count = 0
    for index in range(windows):
        day = signal(index)
        period = tuple(day + timedelta(days=i) for i in range(1, 6))
        for stamp, _, fill, _ in sales:
            if stamp == day:
                result.cash += fill.profit
                wins += fill.profit > 0
                count += 1
        cash = None if missing_from is not None and index >= missing_from else result.cash
        result.marks.append(_WindowMark(day, period, cash, count, 0, 0, wins, 0))
    return result


class StopAttributionTests(unittest.TestCase):
    def test_cash_differences_survive_cancellation_across_adjusted_stop_invoices(self):
        baseline = [sale(0, "A", "1", gross="2"), sale(1, "B", "-1", gross="0", price=99)]
        # An exact trigger can leave substantially more decimals in the
        # settled invoice than a display calculation can retain.
        alternative = [sale(0, "A", "1." + "0" * 90 + "1", gross="2"), baseline[1]]
        prior = {"profit_prior": .4, "sale_rise_prior": .55}
        with localcontext(prec=5):
            totals = sales_report(alternative, prior)
            changes = reconcile_sales(baseline, alternative, prior)
            result = attribute_accounts(book(baseline), book(alternative), baseline, alternative)
        self.assertEqual(totals["net"], 1e-91)
        self.assertEqual(changes["shared"]["net_effect"], 1e-91)
        self.assertEqual(result["common_net_difference"], 1e-91)
        self.assertEqual(result["bridge"]["shared"]["net_effect"], 1e-91)

    @research_arithmetic()
    def test_itemized_subunit_account_reconciliation_at_both_costs(self):
        data = fixture("XLON", "Europe/London", "GBP", unit_scale=.01, lot_size=10, count=210)
        del data["cost_bps"]
        rate = {"name": "commission", "bps": 4, "increment": .01}
        data["charges"] = {"version": 1, "buy": [rate], "sell": [dict(rate)]}
        last = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), last, None).market()
        for multiple in (1, 2):
            terms = _terms(market, None, 100000, multiple)
            left, right = _Portfolio(100000), _Portfolio(100000)
            before, after = [], []
            for i in (199, 204):
                row, = market.candidates(i)
                period = market.sessions[i + 1:i + 6]
                history, vintage = market.signal_series(i), market.at(i + 5)
                for account, sales, score in ((left, before, None), (right, after, .75)):
                    offers = [] if account is right and i == 204 else [row]
                    for fill in account.step(market, i, period, offers, terms, history, vintage):
                        self.assertEqual(fill.status, "completed")
                        pair = {"profit_probability": score, "sale_rise_probability": score}
                        sales.append((market.sessions[i], row["issuer"], fill, pair))
            bridge = attribute_accounts(left, right, before, after)["bridge"]
            self.assertEqual(bridge["net_effect"], float(right.cash - left.cash))
            self.assertEqual(bridge["first_changed_signal"], market.sessions[204].isoformat())
            self.assertEqual(bridge["shared"]["changed"], 0)
            self.assertGreater(bridge["cost_effect"], 0)

    def test_independent_scores_omissions_additions_and_shared_size_after_costs(self):
        before = [sale(0, "A", 9, gross=10, score=None), sale(1, "B", -6, gross=-4, price="99.6"),
                  sale(1, "A", 9, gross=10)]
        after = [sale(0, "A", 9, gross=10), sale(1, "A", 18, gross=20, qty=20, score=.9),
                 sale(1, "C", -4, gross=-3, price="99.7", delay=2)]
        left, right = book(before), book(after)
        result = attribute_accounts(left, right, before, after)
        self.assertEqual(result["full_net_difference"], 11)
        bridge = result["bridge"]
        self.assertEqual((bridge["baseline_net"], bridge["alternative_net"]), (12, 23))
        self.assertEqual(bridge["count"], 4)
        self.assertEqual((bridge["gross_effect"], bridge["cost_effect"], bridge["net_effect"]), (11, 0, 11))
        self.assertEqual(bridge["first_changed_signal"], signal(1).isoformat())
        self.assertEqual(bridge["first_changed_sale"], after[-1][2].day.isoformat())
        for name, count, net, cost in (("omitted", 1, 6, 2), ("shared", 2, 9, -1), ("added", 1, -4, -1)):
            component = bridge[name]
            self.assertEqual((component["count"], component["net_effect"], component["cost_effect"]),
                             (count, net, cost))
        shared = bridge["shared"]
        self.assertEqual((shared["baseline_net"], shared["alternative_net"]), (18, 27))
        self.assertEqual((shared["baseline_costs"], shared["alternative_costs"]), (2, 3))
        self.assertEqual((shared["resized"], shared["quantity_effect"], shared["other_gross_effect"]), (1, 10, 0))
        self.assertEqual(bridge["strongest_listing"], {"ticker": "XNAS:A", "issuer": "A", "net_effect": 9})
        self.assertEqual(bridge["net_excluding_strongest_listing"], 2)
        json.dumps(result, allow_nan=False)

    def test_first_unknown_excludes_completed_sales_even_on_the_same_window(self):
        before = [sale(0, "A", -1), sale(1, "B", 80)]
        after = [sale(1, "C", 90), sale(2, "D", 300)]
        left, right = book(before, 3, missing_from=1), book(after, 3)
        expected = _common_horizon(left, right)
        report = attribute_accounts(left, right, before, after)
        for key in ("status", "common_windows", "excluded_windows", "last_common_end",
                    "common_net_difference", "full_net_difference"):
            self.assertEqual(report[key], expected[key])
        self.assertEqual(report["status"], "partial")
        self.assertIsNone(report["full_net_difference"])
        self.assertEqual(report["bridge"]["count"], 1)
        self.assertEqual(report["bridge"]["net_effect"], 1)
        self.assertEqual(report["bridge"]["net_excluding_strongest_listing"], 0)
        self.assertIsNone(report["bridge"]["cost_effect"])
        self.assertIsNone(report["bridge"]["gross_effect"])

    def test_all_cash_empty_and_no_common_window_are_distinct(self):
        for windows, missing in ((0, None), (2, 0)):
            result = attribute_accounts(book([], windows, missing), book([], windows), [], [])
            self.assertEqual(result["status"], "no_common_window")
            self.assertIsNone(result["full_net_difference"])
            self.assertIsNone(result["bridge"])
        result = attribute_accounts(book([]), book([]), [], [])
        self.assertEqual(result["full_net_difference"], 0)
        self.assertEqual(result["bridge"]["count"], 0)
        for key in ("first_changed_sale", "first_changed_signal", "strongest_listing",
                    "net_excluding_strongest_listing"):
            self.assertIsNone(result["bridge"][key])

    def test_changed_terms_do_not_pass_as_a_pure_quantity_effect(self):
        before = [sale(0, "A", 9, gross=10)]
        after = [sale(0, "A", -21, gross=-20, qty=20, price=99, delay=1)]
        result = attribute_accounts(book(before), book(after), before, after)["bridge"]
        self.assertEqual(result["shared"]["resized"], 1)
        self.assertEqual(result["shared"]["quantity_effect"], 0)
        self.assertEqual(result["shared"]["other_gross_effect"], -30)
        self.assertIsNone(result["strongest_listing"])
        self.assertIsNone(result["net_excluding_strongest_listing"])

    def test_missing_cost_breakdown_is_not_itself_a_changed_sale(self):
        before = [sale(0, "A", 9)]
        after = [sale(0, "A", 9, gross=10)]
        result = attribute_accounts(book(before), book(after), before, after)["bridge"]
        self.assertIsNone(result["first_changed_sale"])
        self.assertIsNone(result["cost_effect"])
        self.assertEqual(result["alternative_costs"], 1)
        self.assertIsNone(result["baseline_costs"])

    def test_listing_aggregation_respects_issuer_and_tiny_net_differences(self):
        before = [sale(0, "A", 0, issuer="OLD"), sale(1, "A", 0, issuer="NEW")]
        after = [sale(0, "A", "1e-30", issuer="OLD"), sale(1, "A", "-1e-30", issuer="NEW")]
        with localcontext() as context:
            context.prec = 2
            result = attribute_accounts(book(before), book(after), before, after)["bridge"]
        self.assertEqual(result["strongest_listing"]["issuer"], "OLD")
        self.assertEqual(result["net_excluding_strongest_listing"], -1e-30)
        self.assertEqual(result["shared"]["net_effect"], 0)
        self.assertIsNone(result["shared"]["cost_effect"])

    def test_disagreement_with_marks_bad_date_and_duplicate_sale_fail(self):
        row = sale(0, "A", 9)
        left, right = book([row]), book([])
        with self.assertRaises(ValueError):
            attribute_accounts(left, right, [sale(0, "A", 8)], [])
        with self.assertRaises(ValueError):
            attribute_accounts(left, right, [sale(0, "A", 9, delay=6)], [])
        with self.assertRaises(ValueError):
            attribute_accounts(book([row, row]), right, [row, row], [])
        right.marks[-1] = replace(right.marks[-1], signal=signal(2))
        with self.assertRaises(ValueError):
            attribute_accounts(left, right, [row], [])
