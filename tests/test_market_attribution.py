"""Reconcile independent closed paper accounts to the same frozen proposals."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.market_attribution import attribute
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_omission_metrics import book, sale


def key(row):
    return row["signal_date"], row["ticker"], row["issuer"]


def decision(row, status="allowed", *, same=False):
    signal = date.fromisoformat(row["signal_date"])
    return {"status": status, "as_of": str(signal if same else signal - timedelta(days=1)),
            "reasons": {"allowed": [], "refused": ["index_trend", "breadth"],
                        "unavailable": ["index_gap"]}[status], "rank": row["rank"]}


class MarketAttributionTests(unittest.TestCase):
    def test_concentration_uses_signal_time_and_issuer_across_symbol_changes(self):
        rows = [sale(0, "OLD", "-3", issuer="SAME"), sale(9, "NEW", "-2", issuer="SAME"),
                sale(9, "B", "9", rank=2), sale(21, "A", "-3")]
        decisions = {key(row): decision(row, "refused") for row in rows}
        filtered = book([], [(row, "market_refused") for row in rows])
        report = attribute(book(rows), filtered, decisions, 0)
        review = report["concentration"]
        self.assertTrue(review["retrospective"] and review["fixed_quantities"])
        for field, n, label, change, remainder, sales in (
            ("signal_year", 2, "2024", "3", "-4", 1),
            ("signal_date", 3, "2024-12-31", "3", "-4", 1),
            ("issuer", 3, "SAME", "5", "-6", 2),
        ):
            group = review[field]
            self.assertEqual(group["groups"], n)
            self.assertEqual(sum(group[k] for k in ("positive", "negative", "flat")), n)
            self.assertEqual(group["largest"], {"key": label, "original_sales": sales, "filtered_sales": 0,
                                                 "original_net": "-" + change, "filtered_net": "0",
                                                 "net_change": change})
            self.assertEqual(group["remaining_net_change"], remainder)
            self.assertEqual(Decimal(change) + Decimal(remainder), Decimal(report["cash"]["net_change"]))

    def test_concentration_includes_resizing_additions_and_unchanged_sales(self):
        report = attribute(*self.comparison(), 0)
        review = report["concentration"]
        self.assertEqual(review["issuer"]["largest"]["key"], "E")
        self.assertEqual(review["issuer"]["remaining_net_change"], "-3.25")
        self.assertEqual(review["issuer"]["flat"], 1)
        self.assertEqual(review["signal_year"]["largest"]["key"], "2024")
        self.assertEqual(review["signal_year"]["remaining_net_change"], "-1.75")
        for field in ("issuer", "signal_year", "signal_date"):
            empty = attribute(book(), book(), {}, 0)["concentration"][field]
            self.assertEqual(empty["groups"], 0)
            self.assertIsNone(empty["largest"])
            self.assertIsNone(empty["remaining_net_change"])

    def test_signed_maximum_can_be_negative_and_ties_use_the_issuer_key(self):
        rows = [sale(0, "Z", "1"), sale(10, "A", "1"), sale(20, "B", "8")]
        decisions = {key(row): decision(row, "refused") for row in rows}
        filtered = book([], [(row, "market_refused") for row in rows])
        review = attribute(book(rows), filtered, decisions, 0)["concentration"]["issuer"]
        self.assertEqual(review["negative"], 3)
        self.assertEqual(review["largest"]["key"], "A")
        self.assertEqual(review["largest"]["net_change"], "-1")
        self.assertEqual(review["remaining_net_change"], "-9")

    def comparison(self):
        rejected = sale(0, "A", "-3")
        missing = sale(5, "B", "6")
        displaced = sale(12, "C", "-1", charge="2")
        full = sale(18, "D", "2")
        small = sale(18, "D", ".75", qty=5, charge=".75")
        added = sale(27, "E", "4.5", charge=".5")
        constant = sale(31, "F", "-1", charge="1.2")
        notice = sale(33, "X", "0")
        prior = sale(34, "Y", "0")
        fixed = [(notice, "issuer_notice"), (prior, "original_rejection")]
        original = book([rejected, missing, displaced, full, constant], [(added, "sector_limit"), *fixed])
        filtered = book([small, added, constant], [(rejected, "market_refused"), (missing, "market_unavailable"),
                                                  (displaced, "budget_limit"), *fixed], Fraction(1, 40))
        decisions = {key(row): decision(row) for row in (constant, added, full, displaced)}
        decisions[key(missing)] = decision(missing, "unavailable")
        decisions[key(rejected)] = decision(rejected, "refused")
        return original, filtered, decisions

    def test_direct_and_indirect_sales_reconcile_gross_net_and_charges_with_separate_missingness(self):
        original, filtered, decisions = self.comparison()
        result = attribute(original, filtered, decisions, 100)
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["reconciled"])
        counts = result["decisions"]
        self.assertEqual([counts[k] for k in ("total", "allowed", "refused", "unavailable")], [6, 4, 1, 1])
        self.assertEqual(counts["reasons"], {"breadth": 1, "index_trend": 1, "index_gap": 1})
        self.assertEqual([result[k]["completed"] for k in ("original", "filtered", "removed", "refused",
                                                          "unavailable", "displaced", "added")], [5, 3, 3, 1, 1, 1, 1])
        self.assertEqual(result["shared_changes"]["quantity"], 1)
        self.assertEqual(result["shared_before"]["sale_rises"], 2)
        self.assertEqual(result["shared_after"]["wins"], 1)
        self.assertEqual(result["displaced"]["sale_rises"], 1)
        self.assertEqual(result["displaced"]["wins"], 0)
        self.assertEqual(result["refused"]["net_pnl"], -3)
        self.assertEqual(result["unavailable"]["net_pnl"], 6)
        self.assertEqual(result["drawdown_change_pp"], 1.5)
        cash = result["cash"]
        self.assertEqual([cash[k] for k in ("original_net", "filtered_net", "net_change", "refused_effect",
                                           "unavailable_effect", "displaced_effect", "added_effect",
                                           "resized_effect", "indirect_effect", "charges_change")],
                         ["3", "4.25", "1.25", "3", "-6", "1", "4.5", "-1.25", "4.25", "-3.75"])
        rows = result.pop("details")
        self.assertEqual([row["effect"] for row in rows],
                         ["refused", "unavailable", "displaced", "resized", "added", "unchanged"])
        self.assertEqual(rows[2]["filtered"]["reason"], "budget_limit")
        self.assertEqual(rows[4]["original"]["reason"], "sector_limit")
        self.assertEqual(rows[3]["original"]["quantity"], 10)
        self.assertEqual(rows[3]["filtered"]["quantity"], 5)
        for limit in (0, 1, 3):
            bounded = attribute(original, filtered, dict(reversed(decisions.items())), limit)
            self.assertEqual(bounded.pop("details"), rows[-limit:] if limit else [])
            self.assertEqual(bounded, result)

    def test_unfilled_original_is_a_blocked_offer_without_sale_credit_and_idle_has_no_rate(self):
        row = sale(1, "W", "10")
        decisions = {key(row): decision(row, "refused", same=True)}
        result = attribute(book([], [(row, "opening_gap")]), book([], [(row, "market_refused")]), decisions, 1)
        self.assertEqual(result["decisions"]["refused"], 1)
        self.assertEqual(result["refused"]["completed"], 0)
        self.assertIsNone(result["refused"]["net_win_rate_pct"])
        self.assertEqual(result["cash"]["net_change"], "0")
        self.assertEqual(result["details"][0]["effect"], "not_purchased")
        self.assertEqual(result["details"][0]["original"]["status"], "unfilled")
        self.assertEqual(attribute(book(), book(), {}, 0)["decisions"]["total"], 0)

    def test_exact_cash_change_survives_rounded_json_totals(self):
        lost = sale(1, "SMALL", "-1e-68")
        common = sale(19, "LARGE", "10")
        original, filtered = book([lost, common]), book([common], [(lost, "market_refused")])
        decisions = {key(lost): decision(lost, "refused"), key(common): decision(common)}
        with localcontext() as context:
            context.prec, context.traps[Inexact] = 5, True
            result = attribute(original, filtered, decisions, 0)
        self.assertEqual(result["original"]["net_pnl"], result["filtered"]["net_pnl"])
        self.assertEqual(Fraction(result["cash"]["net_change"]), Fraction(1, 10**68))
        self.assertEqual(Fraction(result["concentration"]["issuer"]["largest"]["net_change"]), Fraction(1, 10**68))

    def test_reject_invalid_decisions_omitted_opportunities_mixed_clocks_and_ignored_filters(self):
        original, filtered, decisions = self.comparison()
        first = min(decisions)
        for edit in ({"status": "allowed", "reasons": []}, {"status": "unavailable"},
                     {"status": "refused", "reasons": []}, {"reasons": ["gap", "gap"]}, {"reasons": [True]},
                     {"as_of": "2025-01-02"}, {"as_of": first[0]}, {"rank": 2}, {"rank": True},
                     {"as_of": None}, {"extra": 1}):
            changed = deepcopy(decisions)
            changed[first].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                attribute(original, filtered, changed, 0)
        missing = decisions.copy()
        del missing[max(missing)]
        extra = decisions.copy()
        extra[max(original.trail)] = decision(sale(34, "Y", "0"))
        for bad in (missing, extra, None, {}):
            with self.assertRaises(ValueError):
                attribute(original, filtered, bad, 1)
        for limit in (None, -1, True, 101):
            with self.assertRaises(ValueError):
                attribute(original, filtered, decisions, limit)

    def test_one_market_observation_per_signal_and_no_reuse_across_later_signals(self):
        a, b, c = sale(1, "A", "1"), sale(1, "B", "2", rank=2), sale(7, "C", "3")
        original = book([a, b, c])
        decisions = {key(row): decision(row) for row in (a, b, c)}
        for row in (b, c):
            changed = deepcopy(decisions)
            changed[key(row)]["as_of"] = "2024-12-30"
            with self.assertRaises(ValueError):
                attribute(original, book([a, b, c]), changed, 0)
        changed = deepcopy(decisions)
        changed[key(a)] = decision(a, "refused")
        with self.assertRaises(ValueError):
            attribute(original, book([b, c], [(a, "market_refused")]), changed, 0)

    def test_notice_dates_still_bound_the_market_clock_and_details_are_detached(self):
        prior, current = sale(5, "HALTED", "0"), sale(11, "NEW", "-1")
        original = book([current], [(prior, "issuer_notice")])
        filtered = book([], [(prior, "issuer_notice"), (current, "market_refused")])
        decisions = {key(current): decision(current, "refused")}
        event = attribute(original, filtered, decisions, 1)["details"][0]
        event["reasons"].clear()
        self.assertEqual(decisions[key(current)]["reasons"], ["index_trend", "breadth"])
        decisions[key(current)]["as_of"] = "2024-12-31"
        with self.assertRaises(ValueError):
            attribute(original, filtered, decisions, 0)

    def test_validate_settlement_quantity_even_on_removed_sales(self):
        original, filtered, decisions = self.comparison()
        del original.sales[0]["exit_quantity"]
        with self.assertRaises(ValueError):
            attribute(original, filtered, decisions, 0)

    def test_no_future_observation_can_alter_earlier_orders_or_a_same_quantity_exit(self):
        early, blocked, late = sale(0, "A", "2"), sale(7, "B", "3"), sale(14, "C", "4")
        decisions = {key(early): decision(early), key(blocked): decision(blocked, "refused"), key(late): decision(late)}
        original = book([early, blocked, late])
        refused = [(blocked, "market_refused")]
        for bad in (book([late], [*refused, (early, "budget_limit")]),
                    book([sale(0, "A", ".5", qty=5), late], refused),
                    book([early, sale(14, "C", "1")], refused),
                    book([early, {**late, "entry": 99.}], refused),
                    book([early, {**late, "rank": 2}], refused)):
            with self.assertRaises(ValueError):
                attribute(original, bad, decisions, 0)

    def test_incomplete_journals_changed_terms_and_cash_are_refused(self):
        for name, bad in (("cash", Decimal(1)), ("lots", [1]), ("trail", None), ("reserved", False),
                          ("halt", {"reason": "gap"}), ("days", 8), ("price_returns", []),
                          ("adverse", True), ("allocation", "equal"), ("last", date(2025, 6, 29))):
            original, filtered, decisions = self.comparison()
            setattr(filtered, name, bad)
            with self.subTest(field=name), self.assertRaises(ValueError):
                attribute(original, filtered, decisions, 5)

    def test_offers_are_reconciled_on_actual_simulations_across_venues_and_costs(self):
        for venue, zone, currency in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                                      ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            view = market(fixture(venue, zone, currency, count=268))
            row = offer(view, 252)
            signal = str(view.sessions[252])
            decisions = {(signal, row["ticker"], row["issuer"]): {
                "as_of": str(view.sessions[251]), "rank": 1, "status": "unavailable", "reasons": ["no_index"]}}
            for multiple in (1, 2):
                terms = _terms(view, None, 100000, multiple)
                books = [Account(Decimal(100000), terms, "rank", False, {}, "original", 0, track=True, omission=rule)
                         for rule in (None, lambda *_: "market_unavailable")]
                for i in range(252, 268):
                    day = view.at(i).market()
                    for ledger in books:
                        ledger.close(day)
                        if i == 252:
                            ledger.reserve(day, [row], view.sessions[253:], {})
                report = attribute(*books, decisions, 1)
                self.assertEqual(report["unavailable"]["completed"], 1)
                self.assertEqual(report["filtered"]["completed"], 0)
                self.assertEqual(Fraction(report["cash"]["net_change"]), -Fraction(books[0].sales[0]["net_pnl"]))
