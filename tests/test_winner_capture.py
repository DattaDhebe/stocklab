"""Decision changes, missed profitable simulations and unsettled outcomes."""

import json
import unittest
from decimal import Decimal, Inexact, localcontext
from itertools import product

from stock_pick_lab.feedback_review import decision_review
from stock_pick_lab.positive_metrics import Comparison
from tests.test_feedback_review import _report
from tests.test_positive_feedback import LOSS, MISS, REFUSAL, SALE, models


def forecasts(before, after, *, original=True):
    terms = models()
    for name, vote in (("original", original), ("refit", before), ("feedback", after)):
        terms[name].update(profit=Decimal(".55" if vote else ".4"), judgment="kept" if vote else "below_prior")
    return terms


def include(audit, terms, normal, doubled=None, year=2022):
    results = {"normal": normal, "doubled": normal if doubled is None else doubled}
    audit.add(year, 2021, terms, terms is not None and terms["refit"] != terms["feedback"], results, False)


class CaptureTests(unittest.TestCase):
    def test_better_probability_error_and_classification_can_lose_every_winner(self):
        audit = Comparison()
        for sale in [SALE, LOSS, LOSS, LOSS, LOSS]:
            include(audit, forecasts(True, False), sale)
        sample = audit.report()["normal"]
        pool = sample["annual_positive"]
        model = pool["models"]["feedback"]["profit"]
        self.assertLess(model["brier"], pool["models"]["refit"]["profit"]["brier"])
        self.assertEqual(model["accuracy_pct"], model["always_negative_accuracy_pct"])
        self.assertEqual((model["accuracy_pct"], model["positive_calls"]), (80, 0))
        self.assertEqual((model["missed_positives"], model["recall"]), (1, 0))
        capture = sample["winner_capture"]
        self.assertEqual(capture["eligible_wins"], 1)
        self.assertEqual(capture["refit"]["capture_pct"], 100)
        self.assertEqual(capture["feedback"]["capture_pct"], 0)
        self.assertEqual(capture["feedback"]["missed"], 1)
        removed = capture["by_decision"]["removed"]
        self.assertEqual((removed["completed"], removed["wins"], removed["losses"], removed["net_pnl"]),
                         (5, 1, 4, -6))

    def test_overlapping_totals_hide_a_swap_of_winners(self):
        a, b = Comparison(), Comparison()
        for left, right in [(True, True), (False, False)]:
            include(a, forecasts(left, right), SALE)
            include(b, forecasts(left, not right), SALE)
        stable, changed = (x.report()["main"]["normal"]["winner_capture"] for x in [a, b])
        for result in (stable, changed):
            for name in ("refit", "feedback"):
                self.assertEqual((result[name]["captured"], result[name]["missed"]), (1, 1))
        for key in ("removed", "added"):
            self.assertEqual(stable["by_decision"][key]["wins"], 0)
            self.assertEqual(changed["by_decision"][key]["wins"], 1)

    def test_split_costs_years_abstentions_and_break_even(self):
        audit = Comparison()
        flat = dict(SALE, net_pnl=0, net_return=0, win=False)
        include(audit, None, SALE, MISS)
        include(audit, forecasts(True, True, original=False), SALE, LOSS)
        include(audit, forecasts(True, False), SALE, REFUSAL)
        include(audit, forecasts(False, True), LOSS, SALE)
        include(audit, forecasts(True, True), flat, LOSS)
        include(audit, forecasts(False, False), {"status": "skipped"}, MISS)
        include(audit, forecasts(True, True), SALE, year=2024)
        data = audit.report()
        self.assertEqual(data["main"], data["by_signal_year"]["2022"])
        self.assertEqual(data["follow_up"], data["by_signal_year"]["2024"])
        ordinary = data["main"]["normal"]["winner_capture"]
        stress = data["main"]["doubled"]["winner_capture"]
        self.assertEqual(ordinary["eligible_wins"], 1)
        self.assertEqual(ordinary["feedback"]["missed"], 1)
        self.assertEqual(stress["eligible_wins"], 1)
        self.assertEqual(stress["feedback"]["missed"], 0)
        self.assertEqual(stress["unresolved"], 1)
        self.assertEqual(data["normal"]["winner_capture"]["eligible_wins"], 2)
        groups = ordinary["by_decision"]
        self.assertEqual(sum(g["offers"] for g in groups.values()), 6)
        self.assertEqual(groups["abstained"]["wins"], 1)
        self.assertEqual(groups["original_rejection"]["wins"], 1)
        self.assertEqual(groups["both_vetoed"]["skipped"], 1)
        self.assertEqual(groups["retained"]["breakeven"], 1)
        self.assertEqual(groups["retained"]["sale_rises"], 1)
        self.assertEqual(groups["retained"]["net_pnl"], 0)
        self.assertIsNone(stress["by_decision"]["removed"]["net_pnl"])
        self.assertEqual(stress["by_decision"]["removed"]["unfilled"], 1)
        json.dumps(data, allow_nan=False)

    def test_capture_bounds_match_all_resolutions_with_at_least_one_net_winner(self):
        for yes, no, unknown_yes, unknown_no in product(range(3), repeat=4):
            audit = Comparison()
            for vote, settled, unknown in [(True, yes, unknown_yes), (False, no, unknown_no)]:
                for outcome in [SALE] * settled + [MISS] * unknown:
                    include(audit, forecasts(not vote, vote), outcome)
            include(audit, forecasts(False, True), REFUSAL)
            include(audit, forecasts(False, False), LOSS)
            result = audit.report()["normal"]["winner_capture"]
            for name in ("feedback", "refit"):
                branch = result[name]
                fractions = [100 * ((yes+i) if name == "feedback" else (no+j)) / (yes+no+i+j)
                             for i in range(unknown_yes+1) for j in range(unknown_no+1) if yes+no+i+j]
                self.assertEqual(branch["capture_bounds_pct"], [min(fractions), max(fractions)] if fractions else None)
                self.assertEqual(branch["capture_pct"], fractions[0] if yes+no else None)

    def test_kept_below_half_profit_differs_from_binary_call_and_is_independent_of_decimal_context(self):
        terms = forecasts(True, True)
        terms["feedback"]["profit"] = Decimal(".47")
        audit = Comparison()
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            for result in [SALE, SALE, LOSS]:
                include(audit, terms, result)
            include(audit, forecasts(True, False), SALE)
            sample = audit.report()["normal"]
        a = sample["winner_capture"]["feedback"]
        self.assertEqual((a["captured"], a["capture_pct"]), (2, 200 / 3))
        self.assertEqual(sample["annual_positive"]["models"]["feedback"]["profit"]["positive_calls"], 0)
        self.assertEqual(sample["annual_positive"]["models"]["feedback"]["sale_rise"]["recall"], 1)
        self.assertEqual(sample["annual_positive"]["models"]["feedback"]["sale_rise"]["false_positive_calls"], 1)
        self.assertIsNone(sample["feedback_confirmed"]["models"]["feedback"]["profit"]["precision"])
        self.assertEqual(sample, audit.report()["normal"])

    def test_primary_review_copies_the_diagnostic_without_changing_the_fixed_verdict(self):
        report = _report()
        before = decision_review(report)
        comparison = report["swing"]["positive_feedback"]["comparison"]
        audit = Comparison()
        include(audit, forecasts(True, False), SALE)
        capture = audit.report()["main"]["normal"]["winner_capture"]
        comparison["main"]["normal"]["winner_capture"] = capture
        result = decision_review(report)
        diagnostic = result["isolated"]["main"].pop("winner_capture")
        self.assertEqual(diagnostic, capture)
        self.assertEqual(result, before)
        diagnostic["feedback"]["missed"] = 0
        self.assertEqual(capture["feedback"]["missed"], 1)
