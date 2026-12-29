"""Financial outcomes cannot decide which forecast led at the close."""

import json
import unittest
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

from stock_pick_lab.cash_leaders import freeze
from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.cash_ordering import CashOrdering, checked_ordering
from tests.test_cash_metrics import DAY, order


def compare(normal, doubled=None):
    book = CashOrdering("participation")
    book.add(DAY, normal, normal if doubled is None else doubled)
    return book.report()["first_choices"]


class FirstChoiceTests(unittest.TestCase):
    def test_average_forecast_is_unbiased_but_the_first_choice_is_overstated(self):
        rows = [order("B", None, 0, 6, 2), order("A", 1, 8, 2, 8)]
        first = compare(rows, rows[::-1])
        self.assertEqual(first["agreement_dates"], 0)
        self.assertFalse(first["verified_accuracy"] or first["trading_authority"] or first["automatic_promotion"])
        for cost in ("normal", "doubled"):
            choice = first["by_model"]["direct"][cost]
            self.assertEqual(choice["positive"], choice["all"])
            result = choice["all"]
            self.assertEqual(result["outside_top_three"], 1)
            self.assertEqual((result["bias"]["direct"], result["rmse"]["participation"]), (6, 2))
            self.assertEqual(result["pool"], {"dates": 1, "cash_lift": -4., "extra_bias": 6.})
            self.assertEqual((result["completed"], result["wins"], result["win_rate_pct"]), (1, 0, 0.))
            other = first["by_model"]["participation"][cost]["positive"]
            self.assertEqual((other["bias"]["direct"], other["bias"]["participation"]), (-6., 0.))
            self.assertEqual(other["pool"]["cash_lift"], 4.)
            self.assertEqual(first["difference"][cost]["cash_per_date"], 8.)

    def test_worst_charge_breaks_a_tie_only_at_full_precision_before_alphabetical_order(self):
        for exchange in ("XLON", "XTKS", "NSE", "XNAS"):
            rows = [order(exchange + ":11", None, 9, 5, 2), order(exchange + ":02.A", 2, -3, 5, 2)]
            stress = deepcopy(rows)
            stress[0]["forecasts"]["direct"] = Decimal("2.000000000000000000000000000001")
            stress[1]["forecasts"]["direct"] = Decimal(2)
            result = compare(rows, stress)
            self.assertEqual(result, compare(rows[::-1], stress[::-1]))
            a, b = (result["by_model"][k]["normal"]["all"] for k in ("direct", "participation"))
            self.assertEqual((a["ties"], a["wins"], b["ties"], b["wins"]), (0, 1, 1, 0))
            self.assertEqual((a["expectancy"], b["expectancy"]), (9., -3.))
            self.assertIsNone(a["profit_factor"])
            self.assertEqual(b["profit_factor"], 0.)

    def test_even_an_unchanged_leader_requires_the_same_inputs_before_settlement(self):
        rows = [order("A", 1, 4, 7, 5), order("B", 2, 6, 2, 1)]
        decision = freeze(DAY, "participation", (
            (r["ticker"], r["rank"], 1, 1, r["forecasts"], r["forecasts"]) for r in rows
        ))
        book = CashOrdering("participation")
        for update in ({"quantity": 2}, {"rank": None}, {"ticker": "C"},
                       {"forecasts": {**rows[1]["forecasts"], "mean": Decimal(5)}}):
            replacement = [rows[0], {**rows[1], **update}]
            with self.assertRaises(ValueError):
                book.add(DAY, replacement, replacement, frozen=decision)
        book.add(DAY, rows, rows[::-1], frozen=decision)
        self.assertEqual(book.report()["first_choices"], compare(rows))

    def test_refused_and_unknown_leaders_are_never_replaced(self):
        rows = [order("A", 1, 4, 5, 6), order("B", 2, 10, 1, 8)]
        chosen = compare(rows)
        rows[0].update(status="unfilled", net=None)
        refused = compare(rows)
        rows[0]["status"] = "unresolved"
        unknown = compare(rows)
        self.assertEqual(len({r["selection_id"] for r in (chosen, refused, unknown)}), 1)
        a, b = [s["by_model"]["direct"]["normal"]["all"] for s in (refused, unknown)]
        self.assertEqual((a["unfilled"], a["completed"], a["scored"], a["bias"]["direct"]), (1, 0, 1, 5.))
        self.assertIsNone(a["wilson_95_pct"])
        self.assertEqual((b["unresolved"], b["scored"], b["pool"]["dates"]), (1, 0, 0))
        self.assertIsNone(b["bias"]["direct"])
        self.assertIsNone(b["rmse"]["zero"])
        self.assertIsNone(unknown["difference"]["normal"]["cash_per_date"])
        self.assertEqual(unknown["difference"]["normal"]["uncertainty"]["reason"], "missing_pair")
        self.assertEqual(unknown["by_model"]["participation"]["normal"]["all"]["pool"]["dates"], 0)

    def test_nonpositive_leader_remains_visible_without_becoming_an_offer(self):
        ordinary = [order("A", 1, 4, 6, 2), order("B", 2, 9, 2, 1)]
        stress = [order("A", 1, 3, 0, 2), order("B", 2, 6, -1, 1)]
        result = compare(ordinary, stress)
        self.assertEqual(result["agreement_dates"], 1)
        for cost, cash in (("normal", 4), ("doubled", 3)):
            scores = result["by_model"]["direct"][cost]
            self.assertEqual(scores["all"]["dates"], 1)
            self.assertEqual(scores["positive"]["dates"], 0)
            self.assertIsNone(scores["positive"]["win_rate_pct"])
            self.assertEqual(result["difference"][cost]["cash_per_date"], cash)
        stress[0]["forecasts"]["participation"] = Decimal(0)
        stress[1]["forecasts"]["participation"] = Decimal(-1)
        neutral = compare(ordinary, stress)
        self.assertEqual(neutral["difference"]["normal"]["cash_per_date"], 0.)

    def test_fallbacks_and_missing_forecasts_do_not_choose_a_different_ticker(self):
        rows = [order("A", 1, 4, 6, 8), order("B", None, 7, 1, 2)]
        b = deepcopy(rows)
        b[0]["forecasts"] = None
        for data in (compare(rows, b), compare([])):
            self.assertEqual(data["by_model"]["direct"]["normal"]["all"]["dates"], 0)
            self.assertIsNone(data["difference"]["normal"]["cash_per_date"])
        b[0] = dict(b[0], quantity=0, status="unallocated", net=None)
        full = compare(rows, b)["by_model"]["direct"]["normal"]["positive"]
        self.assertEqual((full["outside_top_three"], full["expectancy"]), (1, 7.))
        self.assertEqual(full["pool"]["dates"], 0)

    def test_shared_unknowns_cancel_only_in_a_paired_cash_difference(self):
        rows = [order(status="unresolved")]
        result = compare(rows)
        diff = result["difference"]["normal"]
        self.assertEqual((diff["shared_unresolved"], diff["matched_dates"], diff["cash_per_date"]), (1, 1, 0.))
        self.assertIsNone(result["by_model"]["direct"]["normal"]["positive"]["expectancy"])
        self.assertEqual(diff["uncertainty"]["reason"], "insufficient_dates")

    def test_comparison_uses_ordered_dates_and_actual_cost_specific_results(self):
        book = CashOrdering("participation")
        for i in range(80):
            a = [order("A", 1, 3, 7, 1), order("B", 2, 9, -1, 5)]
            b = [order("A", 1, 2, 6, 1), order("B", 2, 0, -1, 4, status="unfilled")]
            book.add(DAY + timedelta(days=i), a, b)
        first = book.report()["first_choices"]
        for cost, net in (("normal", 6.), ("doubled", -2.)):
            row = first["difference"][cost]
            self.assertEqual(row["cash_per_date"], net)
            self.assertEqual([r["lower"] for r in row["uncertainty"]["blocks"]], [net] * 3)
        json.dumps(first, allow_nan=False)

    def test_changed_error_or_missing_sample_fails_before_rendering(self):
        rows = [order("A", 1, 7), order("B", 2, 6)]
        audit, book = CashOrdering("participation"), CashMetrics()
        audit.add(DAY, rows, rows)
        book.add(DAY, rows, None)
        window = {"states": {"mature": 1}, "normal": book.report(), "doubled": book.report(),
                  "ordering": audit.report()}
        checked_ordering(window, "participation")
        for key, bad in (("wins", 2), ("dates", False), ("bias", {}), ("rmse", None)):
            damaged = deepcopy(window)
            damaged["ordering"]["first_choices"]["by_model"]["direct"]["normal"]["all"][key] = bad
            with self.assertRaises(ValueError):
                checked_ordering(damaged, "participation")
