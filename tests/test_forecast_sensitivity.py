"""Outcomes of unresolved offers can move rates without creating new observations."""

import unittest
from itertools import product

from stock_pick_lab.horizon_benchmark import _results
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_replay import _Vintage
from stock_pick_lab.order_dashboard import _benchmark_card
from tests.test_horizon_metrics import estimate_pair, sale


def sample(complete, excluded=()):
    audit = _Vintage()
    for available, rows in ((True, complete), (False, excluded)):
        for offer, status in rows:
            audit.include(dict(offer, judgment="kept"), {
                "coverage": {"complete": available, "reason": None if available else "missing_session"},
                "normal": status, "doubled": status, "session_gaps": [],
                "benchmark": {"normal": None, "doubled": None},
            })
    return {"mature": len(complete) + len(excluded), "original": audit.report()}


class ForecastSensitivityTests(unittest.TestCase):
    def test_paired_prior_and_positive_call_bounds_match_every_joint_resolution(self):
        # Three unknown observations have 27 resolutions. Each sale has one
        # shared outcome for the model and the prior, or no assessment at all.
        for observed in ([], [(1, 0, 1)], [(0, 1, 1)], [(1, 1, 0), (0, 0, 1), (1, 0, 1)]):
            for size in range(4):
                for pairs in product(((1, 1), (1, 0), (0, 1), (0, 0)), repeat=size):
                    possibilities = [set(), set(), set()]
                    for labels in product((None, 0, 1), repeat=size):
                        graded = observed + [(a, b, y) for (a, b), y in zip(pairs, labels) if y is not None]
                        if not graded:
                            continue
                        differences = sum(int(a == y) - int(b == y) for a, b, y in graded)
                        hits = sum(a * y for a, _, y in graded)
                        calls = sum(a for a, _, _ in graded)
                        actual = sum(y for _, _, y in graded)
                        possibilities[0].add(100 * differences / len(graded))
                        if calls:
                            possibilities[1].add(hits / calls)
                        if actual:
                            possibilities[2].add(hits / actual)
                    observations = [
                        (dict(estimate_pair(.5 if a else .49), profit_prior=.5 if b else .49),
                         {"status": "unresolved"} if y is None else sale() if y else sale(0, 0), None)
                        for a, b, y in observed + [(a, b, None) for a, b in pairs]]
                    scores = summarize(observations)["profit_forecast"]
                    self.assertEqual(scores["unresolved_prior_disagreements"], sum(a != b for a, b in pairs))
                    keys = ("advantage_over_prior_bounds_pp", "precision_bounds", "recall_bounds")
                    for key, options in zip(keys, possibilities, strict=True):
                        self.assertEqual(scores[key], [min(options), max(options)] if options else None,
                                         (observed, pairs, key))

    def test_unknown_outcomes_cannot_improve_observed_sales_or_credit_refused_offers(self):
        pick, abstained = estimate_pair(), estimate_pair(None, None)
        missing = {"status": "unresolved"}
        complete = [(pick, sale()), (pick, sale(-1, -.1)), (abstained, sale(0, 0, False)),
                    (pick, missing), (abstained, missing), (pick, {"status": "unfilled"})]
        excluded = [(pick, missing), (pick, sale()), (pick, {"status": "skipped"}),
                    (pick, {"status": "unfilled"})]
        section = sample(complete, excluded)
        result = _results(section, "normal", "original")
        sales, profit = result["sales"], result["profit"]
        self.assertEqual(sales["net_win_rate_pct"], 100 / 3)
        self.assertEqual(sales["sale_rise_rate_pct"], 200 / 3)
        self.assertEqual(sales["net_win_rate_bounds_pct"], [20, 60])
        self.assertEqual(sales["sale_rise_rate_bounds_pct"], [40, 80])
        self.assertEqual(sales["conditional_coverage_pct"], 60)
        self.assertEqual(result["coverage_stress"]["ungraded"], 4)
        self.assertEqual(result["coverage_stress"]["net_win_rate_bounds_pct"], [100 / 7, 500 / 7])
        self.assertEqual(result["coverage_stress"]["sale_rise_rate_bounds_pct"], [200 / 7, 600 / 7])
        self.assertEqual(profit["unresolved_abstentions"], 1)
        self.assertEqual(profit["advantage_over_prior_pp"], 0)
        self.assertEqual(profit["advantage_over_prior_bounds_pp"], [-100 / 3, 100 / 3])
        self.assertEqual(profit["precision_bounds"], [1 / 3, 2 / 3])
        self.assertEqual(profit["recall_bounds"], [1, 1])
        card = _benchmark_card({"original": result, "horizon": "swing", "cost": "normal",
                                "mature": section["mature"], "pending": 2, "outside_calendar": 0})
        self.assertIn("Possible win rate", card)
        self.assertIn("4 ungraded", card)
        self.assertIn("vs prior", card)

    def test_excluded_early_exits_stay_outside_the_observed_rate(self):
        block = sample([], [(estimate_pair(), sale())])
        result = _results(block, "doubled", "original")
        self.assertIsNone(result["sales"]["net_win_rate_pct"])
        self.assertIsNone(result["sales"]["net_win_rate_bounds_pct"])
        self.assertEqual(result["coverage_stress"]["net_win_rate_bounds_pct"], [0, 100])
        self.assertIsNone(result["profit"]["precision_bounds"])
        self.assertIsNone(result["profit"]["advantage_over_prior_bounds_pp"])

    def test_empty_and_unknown_only_windows_never_get_an_observed_grade(self):
        for n in (0, 1):
            block = sample([(estimate_pair(.2, .7), {"status": "unresolved"})] * n)
            result = _results(block, "normal", "original")
            self.assertIsNone(result["sales"]["sale_rise_rate_pct"])
            self.assertIsNone(result["profit"]["advantage_over_prior_pp"])
            self.assertEqual(result["sales"]["net_win_rate_bounds_pct"], [0, 100] if n else None)
            self.assertEqual(result["profit"]["recall_bounds"], [0, 0] if n else None)
            self.assertEqual(result["direction"]["recall_bounds"], [1, 1] if n else None)
            self.assertEqual(result["direction"]["precision_bounds"], [0, 1] if n else None)

    def test_inconsistent_sale_and_forecast_denominators_fail_before_display(self):
        for name in ("sale_rises", "unresolved_prior_disagreements", "actual_positives"):
            block = sample([(estimate_pair(), sale(-1, -.01))])
            totals = block["original"]["normal"]["all"]
            if name == "sale_rises":
                totals[name] = 2
            elif name == "actual_positives":
                totals["profit_forecast"] = summarize([(estimate_pair(), sale(), None)])["profit_forecast"]
            else:
                totals["profit_forecast"][name] = 1
            with self.subTest(name=name), self.assertRaises(ValueError):
                _results(block, "normal", "original")
