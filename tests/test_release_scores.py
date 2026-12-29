"""Paired forecast scores in a previously selected maturity group."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_walk import _Decision
from stock_pick_lab.release_scores import ReleaseScores
from tests.test_horizon_comparison import forecasts, prediction, sale

DAY = date(2025, 12, 1)
WIN = sale(.03, .02, 2)
LOSS = sale(-.01, -.02, -2)


def decision(day=DAY):
    models = dict(forecasts(), score=prediction(rise=".75", profit=".8", kept=True))
    january = prediction(rise=".25", profit=".2")
    return _Decision(day, day - timedelta(days=2), 300, 120, "adjusted", Decimal(0), models, january)


def outcomes(normal, doubled, *, complete=True):
    return {"coverage": {"complete": complete}, "normal": normal, "doubled": doubled}


class ReleaseScoresTests(unittest.TestCase):
    def test_same_offers_different_costs_and_weighting(self):
        scores = ReleaseScores()
        first = decision()
        original = outcomes(WIN, LOSS)
        frozen = deepcopy((first, original))
        for _ in range(2):
            scores.observe(first, original)
        scores.observe(decision(DAY + timedelta(days=1)), outcomes(LOSS, LOSS))
        report = scores.report()
        self.assertEqual((first, original), frozen)
        self.assertEqual(report["mature_forecasts"]["adjusted"], 3)
        self.assertEqual(report["year_start_offers"], 3)
        normal = report["normal"]["score_minus_original"]
        self.assertEqual(normal["paired"], 3)
        self.assertAlmostEqual(normal["profit_brier_change"], -.16 / 3)
        self.assertEqual(normal["by_date"]["scored_dates"], 2)
        self.assertEqual(normal["by_date"]["profit_brier_change"], .08)
        self.assertEqual(normal["by_date"]["sale_rise_brier_change"], .0625)
        self.assertEqual(normal["by_date"]["reference"]["profit_brier"], .26)
        self.assertEqual(normal["by_date"]["score"]["profit_brier"], .34)
        self.assertEqual(report["doubled"]["score_minus_original"]["profit_brier_change"], .48)
        january = report["normal"]["score_minus_year_start"]
        self.assertEqual(january["profit_brier_change"], -.2)
        self.assertEqual(january["by_date"]["profit_brier_change"], 0)
        self.assertEqual(january["by_date"]["profit_brier_bounds"], [0, 0])
        self.assertEqual(january["profit_brier_bounds"], [-.2, -.2])
        self.assertEqual(january["gross_mse_change_pp2"], 0)
        json.dumps(report, allow_nan=False)

    def test_each_unknown_is_paired_and_incomplete_paths_are_excluded(self):
        scores = ReleaseScores()
        scores.observe(decision(), outcomes({"status": "unresolved"}, {"status": "skipped"}))
        scores.observe(decision(), outcomes({"status": "unfilled"}, LOSS))
        scores.observe(decision(), outcomes(WIN, WIN, complete=False))
        report = scores.report()
        normal = report["normal"]["score_minus_original"]
        self.assertEqual(normal["dispositions"], {"completed": 0, "unresolved": 1, "skipped": 0,
                                                  "unfilled": 1, "excluded": 1})
        self.assertEqual(normal["by_date"]["incomplete"], 1)
        self.assertIsNone(normal["profit_brier_change"])
        self.assertEqual(normal["profit_brier_bounds"], [-.32, .48])
        self.assertEqual(normal["sale_rise_brier_bounds"], [-.1875, .3125])
        self.assertEqual(report["normal"]["score_minus_year_start"]["profit_brier_bounds"], [-.6, .6])
        stress = report["doubled"]["score_minus_year_start"]
        self.assertEqual(stress["dispositions"], {"completed": 1, "unresolved": 0, "skipped": 1,
                                                  "unfilled": 0, "excluded": 1})
        self.assertEqual(stress["profit_brier_bounds"], [.6, .6])
        self.assertEqual(stress["by_date"]["scored_dates"], 1)

    def test_date_ranges_follow_each_reference_and_cost_sample(self):
        scores = ReleaseScores()
        unknown, refused = {"status": "unresolved"}, {"status": "unfilled"}
        scores.observe(decision(), outcomes(WIN, refused))
        scores.observe(decision(), outcomes(unknown, refused))
        later = replace(decision(DAY + timedelta(days=1)), year_start=None)
        scores.observe(later, outcomes(unknown, refused))
        report = scores.report()
        original = report["normal"]["score_minus_original"]
        self.assertEqual(original["by_date"]["scored_dates"], 1)
        self.assertEqual(original["by_date"]["profit_brier_change"], -.32)
        self.assertEqual(original["by_date"]["profit_brier_bounds"], [-.32, .28])
        self.assertEqual(original["by_date"]["sale_rise_brier_bounds"], [-.1875, .1875])
        self.assertNotEqual(original["by_date"]["profit_brier_bounds"], original["profit_brier_bounds"])
        january = report["normal"]["score_minus_year_start"]["by_date"]
        self.assertEqual(january["dates"], 1)
        self.assertEqual(january["profit_brier_bounds"], [-.6, 0])
        self.assertEqual(january["sale_rise_brier_bounds"], [-.5, 0])
        for ref in ("score_minus_original", "score_minus_year_start"):
            doubled = report["doubled"][ref]["by_date"]
            self.assertIsNone(doubled["profit_brier_bounds"])
            self.assertIsNone(doubled["sale_rise_brier_bounds"])

    def test_january_support_is_distinct_from_later_rolling_support(self):
        scores = ReleaseScores()
        pair = outcomes(WIN, LOSS)
        scores.observe(replace(decision(), year_start=None), pair)
        for status in ("abstained", "warmup_year", "insufficient_history"):
            scores.observe(replace(decision(), status=status, year_start=None,
                                   models=None if status == "abstained" else forecasts()), pair)
        report = scores.report()
        self.assertEqual(report["mature_forecasts"],
                         {"adjusted": 1, "abstained": 1, "warmup_year": 1, "insufficient_history": 1})
        self.assertEqual(report["year_start_offers"], 0)
        for cost in ("normal", "doubled"):
            self.assertEqual(report[cost]["score_minus_original"]["paired"], 1)
            frozen = report[cost]["score_minus_year_start"]
            self.assertEqual(frozen["paired"], 0)
            self.assertIsNone(frozen["profit_brier_bounds"])
            self.assertIsNone(frozen["by_date"]["profit_brier_change"])
        report["normal"]["score_minus_original"]["paired"] = 999
        self.assertEqual(scores.report()["normal"]["score_minus_original"]["paired"], 1)

    def test_changes_use_exact_predictions_before_rounding(self):
        scores = ReleaseScores()
        base = prediction(profit=".5")
        models = dict(forecasts(), original=base, score=prediction(profit=".5" + "0" * 72 + "1"))
        item = replace(decision(), models=models, year_start=base)
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            scores.observe(item, outcomes(WIN, LOSS))
            report = scores.report()
        for key in ("score_minus_original", "score_minus_year_start"):
            normal = report["normal"][key]
            self.assertEqual(normal["score"]["profit_brier"], normal["reference"]["profit_brier"])
            self.assertEqual(normal["profit_brier_change"], -1e-74)
            self.assertEqual(report["doubled"][key]["by_date"]["profit_brier_change"], 1e-74)

    def test_only_original_decisions_and_explicit_coverage(self):
        scores = ReleaseScores()
        empty = scores.report()
        for item, original in ((decision().report(), outcomes(WIN, WIN)),
                               (replace(decision(), through=DAY), outcomes(WIN, WIN)),
                               (replace(decision(), status="unknown"), outcomes(WIN, WIN)),
                               (decision(), outcomes(WIN, WIN, complete=1)),
                               (decision(), {"coverage": {"complete": True}, "normal": WIN})):
            with self.assertRaises(ValueError):
                scores.observe(item, original)
            self.assertEqual(scores.report(), empty)
