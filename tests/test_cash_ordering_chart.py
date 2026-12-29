"""Show full-pool order quality separately from the fixed shortlist checks."""

import unittest
from copy import deepcopy
from datetime import date, timedelta

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.order_dashboard import _cash_chart, _cash_order_window
from tests.test_cash_breakdown import _orders
from tests.test_cash_dashboard import _comparison
from tests.test_cash_metrics import DAY, order
from tests.test_dashboard import _Page


def _window(challenger, day, rows, doubled=None, extra_days=()):
    from stock_pick_lab.cash_ordering import CashOrdering

    metrics, stressed = CashMetrics(challenger), CashMetrics(challenger)
    audit = CashOrdering(challenger)
    days = [(rows, doubled), *extra_days]
    for i, (ordinary, expensive) in enumerate(days):
        when = day + timedelta(days=i)
        normal = _orders(ordinary, challenger)
        stress = deepcopy(normal) if expensive is None else _orders(expensive, challenger)
        metrics.add(when, normal, None)
        stressed.add(when, stress, None)
        audit.add(when, normal, stress)
    return {"scheduled_dates": len(days), "states": {"mature": len(days)}, "normal": metrics.report(),
            "doubled": stressed.report(), "ordering": audit.report()}


def _report(challenger):
    review = _comparison()
    if challenger == "two_stage":
        review.pop("participation")
        review["method"] = "two-stage-cash-v1"
    released = [order(net=-1, direct=3, participation=-1), order("B", 2, -2, 2, 1),
                order("C", 3, None, 4, 0, "unresolved"), order("HIDDEN", None, 4, -1, 3)]
    later = [order(direct=0), order("B", 2, None, -2, -1, "unresolved")]
    for key in ("swing", "positional"):
        review[key].update(released=_window(challenger, DAY, deepcopy(released)),
                           later=_window(challenger, date(2021, 1, 1), deepcopy(later)),
                           status="insufficient_evidence")
    return {challenger + "_cash": review, "context": {"data_kind": "synthetic_or_mixed"}}


class CashOrderingChartTests(unittest.TestCase):
    def test_first_choices_compare_both_forecasts_on_each_chosen_order(self):
        rows = [order("PRIVATE", None, -2, 8, 2), order("OTHER", 1, 6, 3, 7)]
        stress = [order("PRIVATE", None, -6, 8, 2), order("OTHER", 1, 2, 3, 7)]
        window = _window("two_stage", DAY, rows, stress)
        html = _cash_order_window("Earlier", window, "two_stage", "Two-stage", "Swing")
        self.assertNotRegex(html, "PRIVATE|OTHER|selection_id")
        self.assertIn("<summary>Direct first choice", html)
        text = " ".join(" ".join(_Page(html).text).split())
        self.assertIn("Same first choice on 0 of 1 scored date,", text)
        self.assertIn("for Swing Earlier", text)
        direct, other = text.split("Direct first choice")[1].split("Two-stage first choice")
        normal, doubled = direct.split("Doubled costs", 1)
        for fact in ("All 1 · Positive 1", "Outside top three 1", "Normal costs",
                     "Scored 1 of 1", "Direct bias +10.00", "Two-stage bias +4.00",
                     "Direct RMSE 10.00", "Two-stage RMSE 4.00", "Wins 0 of 1",
                     "Wilson 95%", "Expectancy -2.00", "Profit factor 0.00",
                     "Complete pool dates 1", "Cash vs pool -4.00", "Extra bias +6.50"):
            self.assertIn(fact, normal)
        self.assertIn("Direct bias +14.00", doubled)
        self.assertIn("Two-stage bias +8.00", doubled)
        for fact in ("Wins 1 of 1", "Direct bias -3.00", "Two-stage bias +1.00", "Cash vs pool +4.00"):
            self.assertIn(fact, other)

    def test_first_choices_expose_missing_evidence_and_unfilled_orders(self):
        rows = [order("A", 1, None, 0, 1, "unresolved"), order("B", 2, None, 0, 2, "unfilled")]
        window = _window("participation", DAY, rows)
        html = _cash_order_window("Later", window, "participation", "Participation", "Positional")
        text = " ".join(" ".join(_Page(html).text).split())
        direct, other = text.split("Direct first choice")[1].split("Participation first choice")
        for fact in ("All 1 · Positive 0", "Ties 1", "Scored 0 of 1", "Unresolved 1",
                     "No known outcomes", "No positive first choices"):
            self.assertIn(fact, direct)
        self.assertNotIn("Direct bias", direct)
        for fact in ("Scored 1 of 1", "Unfilled 1", "Participation bias +2.00",
                     "No completed sales", "No complete multi-stock dates"):
            self.assertIn(fact, other)
        self.assertNotIn("Win rate", other)

    def test_positive_subset_is_separate_when_only_one_cost_is_nonpositive(self):
        window = _window("participation", DAY, [order(net=4, direct=2)], extra_days=[
            ([order(net=-8, direct=4)], [order(net=-9, direct=0)]),
        ])
        html = _cash_order_window("Earlier", window, "participation", "Participation", "Swing")
        text = " ".join(" ".join(_Page(html).text).split())
        self.assertIn("Same first choice on 2 of 2", text)
        direct = text.split("Direct first choice")[1].split("Participation first choice")[0]
        all_dates, positive = direct.split("Positive first choices")
        for fact in ("All 2 · Positive 1", "Wins 1 of 2", "Win rate 50.00%",
                     "Wilson 95% 9.45% to 90.55%", "Direct bias +5.00"):
            self.assertIn(fact, all_dates)
        for fact in ("Wins 1 of 1", "Win rate 100.00%", "Direct bias -2.00"):
            self.assertEqual(positive.count(fact), 2)

    def test_wins_use_completed_sales_at_each_cost_while_dates_include_missing_outcomes(self):
        window = _window("participation", DAY, [order(net=1)], [order(net=-1)], extra_days=[
            ([order(status="unresolved")], None),
        ])
        html = _cash_order_window("Later", window, "participation", "Participation", "Swing")
        text = " ".join(" ".join(_Page(html).text).split())
        direct = text.split("Direct first choice")[1].split("Participation first choice")[0]
        self.assertEqual(direct.count("Scored 1 of 2"), 2)
        self.assertEqual(direct.count("Unresolved 1"), 2)
        normal, doubled = direct.split("Doubled costs")
        self.assertIn("Wins 1 of 1", normal)
        self.assertIn("Profit factor Unavailable", normal)
        self.assertIn("Wins 0 of 1", doubled)
        self.assertIn("Profit factor 0.00", doubled)

    def test_paired_positive_choices_count_idle_dates_and_shared_unknowns(self):
        rows = [order(net=4, direct=0, participation=3)]
        window = _window("participation", DAY, rows, extra_days=[([order(status="unresolved")], None)])
        html = _cash_order_window("Later", window, "participation", "Participation", "Swing")
        text = " ".join(" ".join(_Page(html).text).split())
        for fact in ("Positive first choices · Paired cash", "Participation minus direct",
                     "Cash per date +2.00", "Matched 2 of 2", "Shared unresolved 1",
                     "Intervals need 80 dates"):
            self.assertIn(fact, text)
        window = _window("participation", DAY, [order(direct=0, status="unresolved")])
        html = _cash_order_window("Later", window, "participation", "Participation", "Swing")
        text = " ".join(" ".join(_Page(html).text).split())
        self.assertIn("Cash per date Unavailable", text)
        self.assertIn("Matched 0 of 1", text)
        self.assertIn("Missing paired outcomes", text)

    def test_paired_cash_intervals_keep_costs_separate(self):
        def rows(net):
            return [order(net=net, direct=-1, participation=4)]

        window = _window("two_stage", DAY, rows(3), rows(-1),
                         extra_days=[(rows(3), rows(-1)) for _ in range(79)])
        html = _cash_order_window("Later", window, "two_stage", "Two-stage", "Positional")
        text = " ".join(" ".join(_Page(html).text).split())
        paired = text.split("Positive first choices · Paired cash")[1]
        normal, doubled = paired.split("Doubled costs", 1)
        self.assertIn("Two-stage minus direct", normal)
        for length in (5, 10, 20):
            self.assertIn(f"{length}-date blocks +3.00 to +3.00", normal)
            self.assertIn(f"{length}-date blocks -1.00 to -1.00", doubled)

    def test_error_components_keep_support_visible_even_without_mixed_winners(self):
        report = _report("two_stage")
        html, _ = _cash_chart(report, "USD", "two_stage")
        text = " ".join(" ".join(_Page(html).text).split())
        for label in ("Cash forecast errors", "Daily average", "Within date",
                      "3/4 orders scored", "Dates with multiple scores 0 of 1",
                      "No same-day comparison", "Doubled costs"):
            self.assertIn(label, text)
        later = report["two_stage_cash"]["swing"]["later"]["ordering"]
        later["common_errors"]["doubled"]["within_date_rmse"]["direct"] = 12.
        with self.assertRaisesRegex(ValueError, "cash errors"):
            _cash_chart(report, "USD", "two_stage")

    def test_legacy_reports_are_unchanged_and_partial_comparisons_fail(self):
        report = {"participation_cash": _comparison()}
        html, _ = _cash_chart(report, "USD", "participation")
        self.assertNotIn("Full WATCH pool", html)
        report["participation_cash"]["swing"]["later"]["ordering"] = {}
        with self.assertRaises(ValueError):
            _cash_chart(report, "USD", "participation")

    def test_both_models_show_comparable_dates_and_raw_support_without_changing_the_checks(self):
        for key, name in (("participation", "Participation"), ("two_stage", "Two-stage")):
            with self.subTest(challenger=key):
                report = _report(key)
                original = deepcopy(report)
                html, css = _cash_chart(report, "USD", key)
                self.assertEqual(report, original)
                self.assertNotIn("HIDDEN", html)
                fragment = html.split("Full WATCH pool", 1)[1]
                page = _Page(fragment)
                text = " ".join(" ".join(page.text).split())
                for label in ("Earlier", "Later", "Swing", "Positional", "Direct", name, "0.5 is neutral",
                              "4 orders", "1 winner", "2 non-winners", "1 unknown", "0.000", "1.000",
                              "Difference +1.000", "Possible +0.250 to +1.000", "Missed winners 1 of 1",
                              "Leader changed on 1 of 1 scored date", "0 observed · 1 possible",
                              "AUC Unavailable", "Possible 1.000", "Dates with no positive score 1"):
                    self.assertIn(label, text)
                self.assertEqual(fragment.count("Leader changed"), 4)
                self.assertEqual(fragment.count("Same first choice"), 4)
                self.assertIn("summary:focus-visible", css)
                self.assertIn('aria-hidden="true"', fragment)
                self.assertIn("cash-order", css)
                self.assertNotRegex(fragment, r"<article|<script|https?:")

    def test_no_orders_and_inconsistent_aggregates(self):
        report = _report("participation")
        later = _window("participation", date(2021, 1, 1), [])
        report["participation_cash"]["positional"]["later"] = later
        html, _ = _cash_chart(report, "USD", "participation")
        self.assertIn("No scored dates", html)
        self.assertIn("No first choices available", html)
        later["ordering"]["orders"] = 100
        with self.assertRaises(ValueError):
            _cash_chart(report, "USD", "participation")
