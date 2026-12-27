"""Synthetic reservations, ordinary-cost diagnostics and subsequent settlement."""

import json
import unittest
from decimal import Decimal as D
from fractions import Fraction

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_allocation import allocate
from tests.test_horizon_allocation import holding, market, offer, plans
from tests.test_horizon_sale import action, bar, history, inputs


def reviewed(view, rows, multiple=1, **kwargs):
    return allocate(view, rows, [], _terms(view, None, 100000, multiple), *[D(100000)] * 4,
                    order_review=True, **kwargs)


def account(data, method="original", detail=5, enabled=True, multiple=1, **changes):
    view, row, _, period, terms, _, levels = inputs(data, multiple=multiple, capital=100000)
    row.update(original="kept", spaced="kept", gross_fit="kept", rank=1, levels=levels, expected_gross=.05)
    row.update(changes)
    book = Account(D(100000), terms, "rank", False, {}, method, detail, order_review=enabled)
    signal = view.at(199).market()
    book.close(signal)
    book.reserve(signal, [row], period, {})
    return book, view.at(200).market()


class OrderTests(unittest.TestCase):
    def test_proposal_missing_zero_or_later_veto(self):
        view = market()
        rows = [offer(volume=99), offer("B", 2), offer("C", 3)]
        result = reviewed(view, rows, quantity_check=lambda *_: False)
        self.assertEqual([p["reason"] for p in result],
                         ["size_below_lot", "correlation_limit", "quantity_veto"])
        self.assertEqual([p["order_review"]["proposed_quantity"] for p in result], [0, None, 99])
        self.assertEqual([p["quantity"] for p in result], [0, 0, 0])
        for no_data, row in ((market(cost_bps=None), offer()), (view, offer(stop=0))):
            item = reviewed(no_data, [row])[0]["order_review"]
            self.assertIsNone(item["proposed_quantity"])
            self.assertIsNone(item["gain"])

    def test_tiny_ticket_exact_neutral_boundary_and_no_guess_for_rounded_rates(self):
        fixed = {"name": "ticket", "increment": 1e-7, "fixed": .8950025}
        view = market(charges={"version": 1, "buy": [], "sell": [fixed]})
        for move, accepted in ((.01, False), (.010000000000000002, True)):
            plan, = reviewed(view, [offer(volume=100, expected_gross=move)])
            review = plan["order_review"]
            self.assertEqual((plan["quantity"], review["proposed_quantity"]), (int(accepted), 1))
            self.assertEqual(review["raw_open"], "99.5")
            self.assertEqual(review["break_even"], "1/100")
            self.assertEqual(review["fixed_charges"], "0.8950025")
            self.assertEqual(review["other_charges"], "0")
            self.assertEqual(D(review["gain"]) > 0, accepted)
            if not accepted:
                self.assertEqual((plan["reason"], review["gain"]), ("cost_hurdle", "0"))
        mixed = market(charges={"version": 2, "buy": [], "sell": [fixed],
                                "session": [{"name": "tax", "increment": 1, "bps": 30}]})
        review = reviewed(mixed, [offer(volume=100)])[0]["order_review"]
        self.assertIsNone(review["break_even"])
        self.assertEqual(review["fixed_charges"], "0.8950025")
        self.assertEqual(review["other_charges"], "1")

    def test_stress_changes_size_but_cost_test_keeps_normal_rates(self):
        view = market(cost_bps=20, buy_tax_bps=20, sell_tax_bps=10)
        rows = [offer(expected_gross=.007)]
        for multiple, expected in ((1, 99), (2, 98)):
            plan, = reviewed(view, rows, multiple)
            review = plan["order_review"]
            self.assertEqual(review["proposed_quantity"], expected)
            self.assertEqual(plan["quantity"], expected)
            debit = D("99.5") * D("1.0005") * D("1.003")
            credit = D("99.5") * D(".9995") * D(".998")
            self.assertEqual(Fraction(review["break_even"]), Fraction(debit) / Fraction(credit) - 1)
            self.assertEqual(D(review["gain"]), expected * (D("1.007") * credit - debit))
        rows = [offer(expected_gross=.03), offer("B", 2, expected_gross=.09), offer("C", 3)]
        audits = reviewed(view, rows, allocation="optimize")
        self.assertEqual([item.pop("order_review")["proposed_quantity"] for item in audits], [None, 99, 99])
        self.assertEqual(audits, plans(view, rows, allocation="optimize"))

    def test_gross_fit_uses_same_confirmation_even_when_move_below_minus_one(self):
        data = history()
        book, _ = account(data, "gross_fit", expected_gross=D("-1.09"))
        audit = book.order_report()
        self.assertEqual((audit["cost_hurdle"], audit["reserved"], audit["proposed"]), (1, 0, 1))
        detail, = audit["details"]
        self.assertEqual(detail["forecast"], "-1.09")
        self.assertIsNone(detail["gain"])
        self.assertGreater(detail["proposed_quantity"], 0)
        book, _ = account(data, "gross_fit", expected_gross=D(".01234567890123456789"))
        self.assertEqual(book.events[-1]["expected_gross"], "0.01234567890123456789")
        self.assertEqual(book.order_report()["reserved"], 1)
        with self.assertRaises(ValueError):
            account(data, "gross_fit", spaced="rejected")
        with self.assertRaises(ValueError):
            account(data, expected_gross=-1.09)
        for changes in ({"original": "rejected"}, {"gross_fit": "rejected", "spaced": "rejected"}):
            book, _ = account(data, "gross_fit", **changes)
            self.assertEqual(book.order_report()["unsized"], 1)

    def test_cost_refusal_cause_is_exact_even_with_no_details(self):
        for move, fee, cause in (
            ("-1.1", None, "negative_price"), ("0.001", None, "nonpositive_before_charges"),
            ("0.01", {"fixed": .8950025}, "fixed_charges_decisive"), ("0.002", None, "other_charges"),
            ("0.01", {"fixed": .5, "bps": 100}, "inseparable"),
        ):
            data = history()
            if fee:
                data.update(cost_bps=0, charges={"version": 1, "buy": [],
                                                "sell": [{"name": "fee", "increment": 1e-7, **fee}]})
            for multiple in (1, 2):
                book, _ = account(data, "gross_fit", detail=0, expected_gross=D(move), volume=100, multiple=multiple)
                report = book.order_report()
                self.assertFalse(report["details"])
                self.assertEqual(report["cost_causes"][cause], 1)
                self.assertEqual(sum(report["cost_causes"].values()), report["cost_hurdle"])

    def test_pending_open_refusal_missing_and_split_preserve_original_size(self):
        for case in ("regular", "refused", "missing", "split"):
            data = history()
            if case == "refused":
                bar(data, 1, volume=1)
            if case == "missing":
                del data["bars"][400]
            if case == "split":
                action(data, 1, kind="split", numerator=2, denominator=1)
                bar(data, 1, open=50, high=51, low=49, close=50)
            book, opening = account(data)
            before = book.order_report()
            if case == "regular":
                original = before
            self.assertEqual(before, original)
            self.assertEqual(before["opening"]["pending"], 1)
            book.close(opening)
            audit = book.order_report()
            self.assertTrue(audit["reconciled"])
            counts = audit["opening"]
            self.assertEqual(counts[{"missing": "unresolved", "refused": "unfilled"}.get(case, "filled")], 1)
            self.assertNotEqual(audit["digest"], before["digest"])
            if case in ("regular", "split"):
                self.assertEqual(counts["filled_shares"], before["reserved_shares"] * (2 if case == "split" else 1))
            self.assertEqual(before["opening"]["pending"], 1)
            json.dumps(audit, allow_nan=False)

    def test_no_impact_on_account_or_ledger_and_digest_independent_of_detail(self):
        data = history()
        bar(data, 1, low=95)
        ledgers, audits = [], []
        for enabled, detail in ((False, 5), (True, 5), (True, 0)):
            book, opening = account(data, detail=detail, enabled=enabled)
            book.close(opening)
            ledgers.append(book.report(opening.as_of, None)["ledger_id"])
            self.assertEqual(book.price_returns, [D(str(float(Fraction(95952, 100050) - 1)))])
            audit = book.order_report()
            if enabled:
                self.assertEqual(audit["completed"], 1)
                self.assertEqual(audit["details_omitted"], int(detail == 0))
                audits.append(audit["digest"])
            else:
                self.assertIsNone(audit)
        self.assertEqual(len(set(ledgers)), 1)
        self.assertEqual(len(set(audits)), 1)

    def test_a_supplied_listing_sector_cannot_be_removed_to_evade_exposure_limit(self):
        view, held = market(), [holding(sector="A", exposure=10000)]
        self.assertEqual(plans(view, [offer()], held)[0]["reason"], "sector_limit")
        for stale in (None, "other"):
            plan, = plans(view, [offer(sector=stale)], held)
            self.assertEqual((plan["reason"], plan["quantity"]), ("sector_unavailable", 0))
        self.assertEqual(plans(view, [offer("D", sector="custom")], held)[0]["quantity"], 99)

    def test_recheck_classification_of_open_holdings_before_new_reservations(self):
        claim = {"ticker": "XNAS:H", "issuer": "H", "sector": "A",
                 "received_at": "2025-01-03T05:00:00Z", "reviewed_at": "2025-01-03T06:00:00Z",
                 "expires_at": "2026-04-01T05:00:00Z"}
        held = [holding(exposure=10000)]
        current = market(sector_reviews=[claim])
        for policy in ("rank", "skip", "optimize"):
            with self.subTest(policy=policy):
                first, second = plans(current, [offer("A"), offer("C", 2)], held, allocation=policy)
                self.assertEqual(first["reason"], "sector_limit")
                self.assertGreater(second["quantity"], 0)
        for changes in ({"expires_at": "2025-04-01T05:00:00Z"}, {"reviewed_at": "2025-12-01T05:00:00Z"}):
            uncertain = market(sector_reviews=[dict(claim, **changes)])
            checks = plans(uncertain, [offer(), offer("C", 2)], held)
            self.assertEqual([x["reason"] for x in checks], ["held_sector_unavailable"] * 2)
        future = dict(claim, received_at="2025-12-01T04:00:00Z", reviewed_at="2025-12-01T05:00:00Z")
        later = market(sector_reviews=[future])
        self.assertGreater(plans(later, [offer()], held)[0]["quantity"], 0)
        self.assertEqual(held[0]["sector"], "H")

    def test_mutation_of_reused_signal_cache_or_during_checks_is_refused(self):
        for target in ("sector", "issuer", "bar", "cached", "source"):
            view, cache = market(), {}
            rows = [offer(), offer("C", 2)]
            plans(view, rows, returns_cache=cache)
            if target == "sector":
                view.evidence.sectors["XNAS:A"] = "other"
            elif target == "issuer":
                view.evidence.issuers["XNAS:A"] = "other"
            elif target == "bar":
                view.evidence.bars.pop()
            elif target == "source":
                view.evidence._source.listings.pop()
            else:
                with self.assertRaises(TypeError):
                    del cache["returns"].series["XNAS:A"][view.as_of]
                continue
            with self.assertRaises(ValueError):
                plans(view, rows, returns_cache=cache)
        view = market()

        def change(*_):
            view.evidence.sectors["XNAS:A"] = "other"
            return True

        with self.assertRaises(ValueError):
            reviewed(view, [offer()], quantity_check=change)
