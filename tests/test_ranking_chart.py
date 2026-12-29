"""Score ordering, class balance and abstentions in the offline order review."""

import unittest
from unittest.mock import patch

from stock_pick_lab.order_dashboard import _benchmark_bars, _benchmark_chart


def forecasts():
    # In descending score order the labels are +, -, (+ and - tied), -, -.
    # Only the tied pair shares a mixed date. The final negative has no date.
    return {
        "scored": 6, "abstained": 2, "actual_positives": 2, "positive_calls": 2,
        "correct_positive_calls": 1, "missed_positives": 1, "correct_negatives": 3,
        "accuracy_pct": 100 * 4 / 6, "prior_accuracy_pct": 50, "always_negative_accuracy_pct": 100 * 4 / 6,
        "advantage_over_prior_pp": 100 / 6, "unresolved_predictions": 0, "advantage_over_prior_bounds_pp": None,
        "ranking": {
            "positives": 2, "positive_abstentions": 1, "prevalence": 2 / 6, "specificity": 3 / 4,
            "roc_auc": 6.5 / 8, "pairs": 8, "tied_pairs": 1, "average_precision": .75,
            "scored_dates": 3, "mixed_dates": 1, "within_date_auc": .5, "undated": 1,
        },
    }


class RankingChartTests(unittest.TestCase):
    def test_both_forecasts_remain_visible_when_the_account_selector_hides_articles(self):
        coverage = dict.fromkeys(("unresolved_before_entry", "unresolved_after_entry", "unresolved_stage_unknown",
                                  "missing_opening_session", "unfilled", "skipped"), 0)
        original = {
            "direction": forecasts(), "profit": forecasts(), "included": coverage, "excluded": coverage,
            "excluded_paths": 0, "coverage_stress": {"ungraded": 0},
            "sales": {"wins": 3, "completed": 8, "net_win_rate_pct": 37.5, "wilson_95_pct": None},
        }
        case = {"original": original, "horizon": "swing", "cost": "normal", "mature": 8, "pending": 0,
                "outside_calendar": 0}
        with patch("stock_pick_lab.horizon_benchmark.benchmark_summary", return_value={"cases": [case]}):
            page = _benchmark_chart({})
        self.assertNotIn("<article", page)
        self.assertIn("0.5 is neutral", page)
        for part in page.split("<h4>")[1:]:
            for text in ("Pooled ROC AUC", "0.8125", "Within-date AUC", "0.5000", "8 pairs", "1 tied",
                         "1 of 3 scored dates", "1 undated", "Average precision", "75.00%", "Positive share",
                         "33.33%", "Specificity 75.00%", "3 of 4 negatives", "Missed 1 of 2 scored positives",
                         "1 of 3 observed positives had no score"):
                self.assertIn(text, part)
            self.assertIn('aria-hidden="true"><i style="width:81.250000%"', part)
        self.assertEqual(page.count("Pooled ROC AUC"), 2)

    def test_missing_classes_and_abstentions_remain_visible_without_artificial_scores(self):
        for total, positives in ((6, 0), (6, 6), (0, 0)):
            data = forecasts()
            negatives = total - positives
            data.update(scored=total, actual_positives=positives, positive_calls=0, correct_positive_calls=0,
                        missed_positives=positives, correct_negatives=negatives,
                        accuracy_pct=100 if negatives else 0, always_negative_accuracy_pct=100 if negatives else 0)
            data["ranking"].update(positives=positives, prevalence=positives / total if total else None,
                                   specificity=1 if negatives else None, roc_auc=None, pairs=0, tied_pairs=0,
                                   average_precision=None, scored_dates=total, mixed_dates=0,
                                   within_date_auc=None, undated=0)
            with self.subTest(total=total, positives=positives):
                page = _benchmark_bars("Profit after costs", data)
                self.assertGreaterEqual(page.count("Unavailable"), 3)
                self.assertIn(f"1 of {positives + 1} observed positives had no score", page)
                if not total:
                    self.assertIn("No scored forecasts", page)
                    self.assertNotIn("width:", page)
                if not negatives:
                    self.assertIn("Specificity Unavailable", page)

    def test_invalid_scores_and_denominators_are_rejected(self):
        for key, value in (("roc_auc", True), ("within_date_auc", float("nan")), ("average_precision", 1.01),
                           ("prevalence", -1), ("specificity", 2), ("tied_pairs", -1), ("pairs", 7.5),
                           ("positive_abstentions", 3), ("mixed_dates", True), ("undated", "<script>")):
            data = forecasts()
            data["ranking"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                _benchmark_bars("Price direction", data)
