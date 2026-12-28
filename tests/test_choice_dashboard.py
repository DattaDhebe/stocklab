"""The offline purchase comparison must explain each denominator without exposing lists."""

import unittest
from copy import deepcopy

from stock_pick_lab.choice_dashboard import render_choices
from stock_pick_lab.choice_metrics import ChoiceMetrics
from tests.test_dashboard import _Page


def sample():
    summary = {
        "dates": 12, "listings": 75, "changed_dates": 4, "choice_dates": 10,
        "complete_dates": 8, "incomplete_dates": 2,
        "mean_cash": {"chosen": 10.25, "reference": -5.125, "uniform": 0, "cash": 0},
        "winner_frequency": {"chosen": .75, "reference": .5, "uniform": .625, "cash": 0},
        "winner_bounds": {"chosen_minus_reference": [0, .4], "chosen_minus_uniform": [-.1, .2]},
        "details": ["PRIVATE_TICKER"],
    }
    return {"currency": "USD", "before": "2025-05-31",
            **{h: {k: {cost: {"purchase": deepcopy(summary)} for cost in ("normal", "doubled")}
                   for k in ("released", "later")} for h in ("swing", "positional")}}


def unavailable(metrics):
    metrics.update(complete_dates=0, incomplete_dates=metrics["choice_dates"])
    for field in ("mean_cash", "winner_frequency"):
        metrics[field] = dict.fromkeys(metrics[field])


def with_overlap():
    review = sample()
    case = review["swing"]["released"]["normal"]
    case["sales"] = {"profit_first": {"offers": 31, "wins": 12, "completed": 22, "unknown": 4, "no_fill": 5}}
    case["overlap"] = {
        "qualifying_dates": 11, "disjoint_windows": 3,
        "profit_first": {
            "first": {"offers": 11, "wins": 4, "completed": 6, "unknown": 1, "no_fill": 4},
            "repeat": {"offers": 20, "wins": 8, "completed": 16, "unknown": 3, "no_fill": 1},
            "details": ["PRIVATE_ISSUER"],
        },
    }
    return review, case


class ChoiceDashboardTests(unittest.TestCase):
    def test_overlap_compares_sales_across_all_mature_dates_in_the_period(self):
        review, case = with_overlap()
        page = render_choices(review)
        for label in ("First offers (11)", "4 wins in 6 sales", "Repeat offers (20)", "8 wins in 16 sales",
                      "3 disjoint windows across 11 qualifying dates", "all mature dates in each period",
                      "scheduled end", "refusal or early sale", "can still overlap"):
            self.assertIn(label, page)
        self.assertNotIn("PRIVATE_", page)
        del case["overlap"]
        legacy = render_choices(review)
        self.assertNotIn("Repeat offers", legacy)
        self.assertNotIn("scheduled end", legacy)
        self.assertIn("12 wins in 22 completed sales", legacy)

    def test_single_qualifying_date_needs_no_repeat_or_completed_sale(self):
        review, case = with_overlap()
        case["purchase"] = ChoiceMetrics().report()
        case["purchase"].update(dates=1, listings=1)
        first = {"offers": 1, "completed": 0, "wins": 0, "unknown": 1, "no_fill": 0}
        case["sales"]["profit_first"] = first.copy()
        case["overlap"].update(qualifying_dates=1, disjoint_windows=1,
                               profit_first={"first": first, "repeat": dict.fromkeys(first, 0)})
        page = render_choices(review)
        self.assertIn("1 disjoint window across 1 qualifying date", page)
        self.assertIn("First offers (1)", page)
        self.assertIn("Repeat offers (0)", page)
        self.assertIn("No completed sales", page)

    def test_rejects_unreconciled_issuer_groups_and_impossible_window_counts(self):
        for key, value in (("qualifying_dates", 13), ("disjoint_windows", 12), ("disjoint_windows", 0),
                           ("qualifying_dates", 0), ("disjoint_windows", True), ("disjoint_windows", -1)):
            review, case = with_overlap()
            case["overlap"].update(disjoint_windows=0)
            case["overlap"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                render_choices(review)
        for key in ("offers", "wins", "completed", "unknown", "no_fill"):
            review, case = with_overlap()
            case["sales"]["profit_first"][key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_choices(review)
        for key, value in (("wins", 7), ("unknown", True), ("no_fill", -1), ("offers", None)):
            review, case = with_overlap()
            case["overlap"]["profit_first"]["first"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_choices(review)

    def test_the_sale_denominator_stays_distinct_from_dates_with_a_winner(self):
        review = sample()
        case = review["swing"]["released"]["normal"]
        case["sales"] = {"profit_first": {"wins": 6, "completed": 16, "unknown": 1}}
        one = review["positional"]["later"]["normal"]["purchase"]
        one.update(dates=1, listings=5, choice_dates=1, complete_dates=1, incomplete_dates=0, changed_dates=0)
        page = render_choices(review)
        self.assertIn("6 wins in 16 completed sales", page)
        self.assertIn("1 date · 5 listings · 1 choice date · 0 changed", page)
        self.assertNotIn("1 dates", page)
        case["sales"]["profit_first"]["completed"] = 5
        with self.assertRaises(ValueError):
            render_choices(review)

    def test_eight_offline_comparisons_have_cost_date_and_horizon_context(self):
        report = sample()
        report["positional"]["later"]["doubled"]["purchase"]["mean_cash"]["chosen"] = 20.5
        original = deepcopy(report)
        fragment = render_choices(report)
        self.assertEqual(original, report)
        self.assertEqual(fragment, render_choices(report))
        page = _Page(fragment)
        tokens = " ".join(page.text)
        for value in ("Swing", "Positional", "Released", "Later", "Normal costs", "Doubled costs",
                      "2025-05-31", "USD", "10 choice dates", "75 listings", "4 changed", "8 complete",
                      "2 incomplete", "at least one", "+10.25", "+20.50", "62.5%", "-10.0 to +20.0 pp"):
            self.assertIn(value, tokens)
        self.assertEqual(tokens.count("+20.50"), 1)
        tags = [tag for tag, _ in page.tags]
        self.assertEqual(tags.count("table"), 8)
        self.assertEqual(tags.count("caption"), 8)
        self.assertEqual(sum(attrs.get("scope") == "row" for _, attrs in page.tags), 24)
        self.assertFalse(set(tags).intersection({"script", "article", "a", "img", "link", "iframe", "object"}))
        self.assertNotRegex(fragment, r"PRIVATE_|https?:|@import|url\(")

    def test_shared_cash_scale_extends_both_ways_from_zero(self):
        report = sample()
        report["swing"]["released"]["doubled"]["purchase"]["mean_cash"]["chosen"] = 20.5
        fragment = render_choices(report)
        self.assertIn("left:50.0000%;width:25.0000%", fragment)
        self.assertIn("left:37.5000%;width:12.5000%", fragment)
        self.assertIn("left:50.0000%;width:50.0000%", fragment)
        report["swing"]["released"]["normal"]["purchase"]["mean_cash"]["chosen"] = -0.000125
        self.assertIn("-0.000", render_choices(report))

    def test_confirmed_no_fills_keep_zero_bars_and_zero_frequencies(self):
        metrics, report = ChoiceMetrics(), sample()
        metrics.add(dict.fromkeys("ABCD", (0, None)), ("A", "B", "C"), ("B", "C", "D"))
        pair = report["swing"]["released"]
        for cost in ("normal", "doubled"):
            pair[cost]["purchase"] = metrics.report()
        fragment = render_choices(report)
        self.assertIn("left:50.0000%;width:0.0000%", fragment)
        self.assertEqual(fragment.count("<td>0.0%</td>"), 6)
        self.assertEqual(fragment.count("0.0 to 0.0 pp"), 4)

    def test_incomplete_dates_keep_their_bounds_even_when_every_mean_is_unavailable(self):
        report = sample()
        metrics = report["swing"]["released"]["normal"]["purchase"]
        unavailable(metrics)
        metrics["winner_bounds"]["chosen_minus_uniform"] = [-.125, .125]
        fragment = render_choices(report)
        self.assertIn("No complete choice dates", fragment)
        self.assertIn("-12.5 to +12.5 pp", fragment)
        metrics.update(changed_dates=0, choice_dates=0, incomplete_dates=0, winner_bounds=None)
        fragment = render_choices(report)
        self.assertIn("No choice dates", fragment)
        self.assertNotIn("-12.5 to +12.5 pp", fragment)

    def test_rejects_unsafe_or_inconsistent_display_values(self):
        for path, bad in ((("currency",), "<img>"), (("before",), "2025-02-29"),
                          (("complete_dates",), 7), (("dates",), True),
                          (("mean_cash", "reference"), float("nan")),
                          (("mean_cash", "chosen"), "</td>"), (("winner_frequency", "uniform"), 1.01),
                          (("winner_bounds", "chosen_minus_reference"), [.1, -.1])):
            with self.subTest(path=path), self.assertRaises(ValueError):
                report = sample()
                data = report if path[0] in report else report["positional"]["later"]["doubled"]["purchase"]
                if len(path) == 2:
                    data = data[path[0]]
                data[path[-1]] = bad
                render_choices(report)
