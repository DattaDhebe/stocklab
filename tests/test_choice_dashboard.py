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


class ChoiceDashboardTests(unittest.TestCase):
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
