"""Synthetic closing decisions with a double-cost hurdle and separate execution terms."""

import unittest
from decimal import Decimal as D
from fractions import Fraction

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_allocation import allocate
from tests.test_horizon_allocation import market, offer
from tests.test_horizon_sale import bar, history, inputs
from tests.test_order_review import reviewed


def _reserve(data, *, multiple=1, stressed=True, detail=5, move=.05, original="kept"):
    view, row, _, period, terms, _, levels = inputs(data, multiple=multiple, capital=100000)
    row.update(original=original, rank=1, levels=levels, expected_gross=move)
    book = Account(D(100000), terms, "rank", False, {}, "original", detail,
                   track=True, order_review=True, stress_hurdle=stressed)
    signal = view.at(199).market()
    book.close(signal)
    book.reserve(signal, [row], period, {})
    return book, view.at(200).market()


class StressedAllocationTests(unittest.TestCase):
    def test_stressed_gain_rechecks_the_actual_size_without_changing_budget_terms(self):
        view = market(cost_bps=20, buy_tax_bps=20, sell_tax_bps=10)
        rows = [offer(expected_gross=.007)]
        for multiple, quantity in ((1, 99), (2, 98)):
            default, = reviewed(view, rows, multiple)
            self.assertEqual([default], reviewed(view, rows, multiple, stress_hurdle=False))
            self.assertEqual(default["quantity"], quantity)
            plan, = reviewed(view, rows, multiple, stress_hurdle=True)
            review = plan["order_review"]
            self.assertEqual((plan["quantity"], plan["reason"]), (0, "cost_hurdle"))
            self.assertEqual(review["proposed_quantity"], quantity)
            debit = D("99.5") * D("1.001") * D("1.006")
            credit = D("99.5") * D(".999") * D(".996")
            self.assertEqual(Fraction(review["break_even"]), Fraction(debit) / Fraction(credit) - 1)
            self.assertEqual(D(review["gain"]), quantity * (D("1.007") * credit - debit))

    def test_zero_and_neighboring_forecasts_use_the_doubled_fixed_invoice(self):
        fee = {"name": "ticket", "increment": .0000001, "fixed": .3975025}
        view = market(charges={"version": 1, "buy": [], "sell": [fee]})
        for move, gain in ((.009999999999999998, "-0.000000000000000198801"), (.01, "0"),
                           (.010000000000000002, "0.000000000000000198801")):
            rows = [offer(volume=100, expected_gross=move)]
            plan, = reviewed(view, rows, stress_hurdle=True)
            review = plan["order_review"]
            self.assertEqual((review["gain"], review["break_even"], review["fixed_charges"]),
                             (gain, "1/100", "0.795005"))
            self.assertEqual(plan["quantity"], int(D(gain) > 0))
            self.assertEqual(reviewed(view, rows)[0]["quantity"], 1)

    def test_rounded_invoice_can_admit_only_one_share_without_searching_for_a_better_size(self):
        fee = {"name": "rounded", "increment": 1, "bps": 50}
        view = market(charges={"version": 1, "buy": [], "sell": [fee]})
        rows = [offer(expected_gross=.006)]
        # The ordinary sale crosses the rounding boundary, the more slipped sale does not.
        normal, = reviewed(view, [offer(volume=100, expected_gross=.006)])
        self.assertEqual(normal["reason"], "cost_hurdle")
        for cash, quantity, accepted in ((101, 1, 1), (202, 2, 0)):
            plan, = allocate(view, rows, [], _terms(view, None, 100000), D(cash), *[D(100000)] * 3,
                             order_review=True, stress_hurdle=True)
            self.assertEqual(plan["order_review"]["proposed_quantity"], quantity)
            self.assertEqual(plan["quantity"], accepted)
            self.assertEqual(plan["order_review"]["charges"], "0" if accepted else "2")

    def test_mixed_standalone_lines_and_one_lot_less_are_repriced(self):
        view = market(charges={"version": 1, "buy": [{"name": "fixed", "increment": 1, "fixed": 1}],
                               "sell": [{"name": "variable", "increment": .01, "bps": 1}]})
        small, = reviewed(view, [offer(volume=100, expected_gross=.01)], stress_hurdle=True)
        row = small["order_review"]
        self.assertEqual((row["fixed_charges"], row["other_charges"], row["charges"]), ("2", "0.02", "2.02"))
        self.assertEqual(row["cost_cause"], "fixed_charges_decisive")
        larger, = reviewed(view, [offer(volume=300, expected_gross=.01)], stress_hurdle=True)
        self.assertEqual(larger["quantity"], 3)
        smaller = larger["order_review"]["one_lot_less"]
        self.assertEqual((smaller["status"], smaller["quantity"], smaller["charges"]), ("nonpositive", 2, "2.04"))

    def test_scaled_board_lot_uses_more_expensive_session_invoice_after_rounding(self):
        for fixed, amount, variable in ((.25, "0.5", "2"), (1.5, "6", "0")):
            lines = [{"name": "flat", "increment": .01, "fixed": fixed},
                     {"name": "step", "increment": 1, "bps": 40}]
            view = market(charges={"version": 2, "buy": [], "sell": [], "session": lines},
                          unit_scale=.01, lot_size=100)
            plan, = reviewed(view, [offer(volume=19999, expected_gross=.04)], stress_hurdle=True)
            detail = plan["order_review"]
            self.assertEqual(detail["proposed_quantity"], 100)
            self.assertEqual((detail["fixed_charges"], detail["other_charges"]), (amount, variable))
            self.assertIsNone(detail["break_even"])

    def test_optimizer_orders_positive_proposals_by_the_selected_hurdle(self):
        view = market()
        rows = [offer(expected_gross=.004), offer("B", 2, expected_gross=.0065, volume=5000)]
        baseline = reviewed(view, rows, allocation="optimize")
        stress = reviewed(view, rows, allocation="optimize", stress_hurdle=True)
        self.assertEqual([p["quantity"] for p in baseline], [99, 0])
        self.assertEqual([p["quantity"] for p in stress], [0, 50])
        self.assertEqual([p["allocation_rank"] for p in stress], [2, 1])
        self.assertEqual(stress[0]["reason"], "correlation_limit")

    def test_realized_invoices_and_reservations_still_use_the_execution_terms(self):
        data = history()
        bar(data, 1, low=95)
        for multiple in (1, 2):
            baseline, opening = _reserve(data, multiple=multiple, stressed=False)
            stress, _ = _reserve(data, multiple=multiple)
            self.assertEqual(stress.order_report()["reserved"], 1)
            self.assertNotEqual(stress.order_report()["digest"], baseline.order_report()["digest"])
            for key in ("quantity", "reserved", "planned_stop_loss"):
                self.assertEqual(stress.lots[0].plan[key], baseline.lots[0].plan[key])
            for book in (baseline, stress):
                book.close(opening)
                self.assertEqual(book.order_report()["completed"], 1)
            self.assertEqual(stress.sales, baseline.sales)
            self.assertEqual(stress.cash, baseline.cash)

    def test_experiment_retains_approval_and_does_not_read_future_openings(self):
        data = history()
        book, _ = _reserve(data, original="rejected")
        self.assertEqual(book.order_report()["reasons"], {"original_rejection": 1})
        self.assertEqual(book.order_report()["unsized"], 1)
        before, _ = _reserve(data, move=.004)
        self.assertEqual(before.order_report()["cost_hurdle"], 1)
        bar(data, 1, low=95)
        after, _ = _reserve(data, move=.004, detail=0)
        self.assertEqual(before.order_report()["digest"], after.order_report()["digest"])
        self.assertEqual(before.trail, after.trail)

    def test_stress_hurdle_requires_an_independent_tracked_order_review(self):
        view = market()
        terms = _terms(view, None, 100000)
        for changes in ({"stress_hurdle": 1}, {"order_review": False}, {"gross_fit": True},
                        {"lot_filter": True}, {"quantity_check": lambda *_: True}):
            options = {"stress_hurdle": True, "order_review": True, **changes}
            with self.subTest(options=options), self.assertRaises(ValueError):
                allocate(view, [], [], terms, *[D(100000)] * 4, **options)
        for changes in ({"stress_hurdle": 1}, {"track": False}, {"track": 1}, {"order_review": False},
                        {"method": "confirmed"}, {"quantity_audit": object()}, {"openings": object()},
                        {"omission": object()}, {"lot_filter": True}, {"slot_repricing": True}):
            options = {"stress_hurdle": True, "order_review": True, "track": True, "method": "original", **changes}
            with self.subTest(options=options), self.assertRaises(ValueError):
                Account(D(100000), terms, "rank", False, {}, detail=1, **options)
