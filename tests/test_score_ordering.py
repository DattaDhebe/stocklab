"""Can an estimate rank winners even when a fixed cutoff misses them?"""

import json
import unittest
from decimal import Inexact, localcontext
from itertools import product

from stock_pick_lab.horizon_benchmark import _results
from stock_pick_lab.horizon_metrics import summarize
from tests import test_horizon_replay
from tests.test_forecast_sensitivity import sample
from tests.test_horizon_metrics import estimate_pair, sale


def offer(p, win, day=None, *, rose=None, direction=None):
    forecast = estimate_pair(p, direction)
    if day is not None:
        forecast["signal_date"] = day
    result = sale(1 if win else -1, .01 if win else -.01, win if rose is None else rose)
    return forecast, result, None


def rank(rows):
    return summarize(rows)["profit_forecast"]["ranking"]


class OrderingTests(unittest.TestCase):
    def test_perfect_ordering_can_still_miss_every_winner(self):
        rows = [offer(.49, True, "2025-02-10")] + [offer(.1, False, "2025-02-10")] * 4
        data = summarize(rows)["profit_forecast"]
        self.assertEqual(data["accuracy_pct"], 80)
        r = data["ranking"]
        self.assertEqual((r["roc_auc"], r["average_precision"], r["within_date_auc"]), (1, 1, 1))
        self.assertEqual((r["prevalence"], r["ap_minus_prevalence"]), (.2, .8))
        self.assertEqual((r["recall"], r["specificity"], r["balanced_accuracy_pct"]), (0, 1, 50))
        self.assertIsNone(r["precision"])
        self.assertEqual((r["pairs"], r["higher_pairs"], r["tied_pairs"]), (4, 4, 0))
        self.assertEqual((r["mixed_dates"], r["scored_dates"], r["undated"]), (1, 1, 0))

    def test_equal_date_weight_and_single_class_dates_distinct_from_pooled(self):
        rows = [offer(.9, True, "2024-01-05"), offer(.8, False, "2024-01-05"),
                offer(.2, True, "2024-01-08"), offer(.3, False, "2024-01-08"),
                offer(.4, False, "2024-01-08"), offer(.1, False, "2025-01-08")]
        r = rank(reversed(rows))
        self.assertEqual((r["pairs"], r["higher_pairs"], r["tied_pairs"]), (8, 5, 0))
        self.assertEqual((r["roc_auc"], r["mixed_dates"], r["scored_dates"]), (.625, 2, 3))
        self.assertEqual(r["within_date_auc"], .5)
        self.assertEqual(r["average_precision"], .7)
        self.assertEqual(r["by_signal_year"]["2024"]["roc_auc"], .5)
        self.assertIsNone(r["by_signal_year"]["2025"]["roc_auc"])
        self.assertEqual(r, rank(rows))

    def test_split_ties_are_one_threshold_and_half_a_pair(self):
        rows = [offer(.6, False), offer(.5, True), offer(.5, False), offer(.5, True), offer(.4, True)]
        r = rank(rows)
        self.assertEqual((r["higher_pairs"], r["tied_pairs"], r["pairs"]), (0, 2, 6))
        self.assertAlmostEqual(r["roc_auc"], 1 / 6)
        self.assertAlmostEqual(r["average_precision"], (2 / 4 * 2 + 3 / 5) / 3)
        self.assertEqual((r["positive_calls"], r["correct_positive_calls"]), (4, 2))
        self.assertIsNone(r["within_date_auc"])
        self.assertEqual(r["undated"], 5)
        self.assertEqual(r, rank(rows[::-1]))

    def test_yearly_comparisons_exclude_undated_sales_and_years_without_mixed_dates(self):
        rows = [offer(.9, True, "2022-05-10"), offer(.2, False, "2022-05-10"),
                offer(.6, True, "2023-02-01"), offer(.6, False, "2023-02-01"),
                offer(.9, True, "2024-07-04"), offer(.2, False, "2024-07-05"), offer(.8, True)]
        r = rank(rows)
        self.assertEqual((r["comparable_years"], r["years_above_baselines"]), (2, 1))
        self.assertEqual((r["undated"], r["mixed_dates"], r["scored_dates"]), (1, 2, 4))
        self.assertEqual(r["within_date_auc"], .75)
        self.assertEqual(r["by_signal_year"]["2023"]["ap_minus_prevalence"], 0)

    def test_exact_order_before_display_rounding(self):
        low = offer(.5, True, "2025-03-17")
        high = offer(.5, False, "2025-03-17")
        low[0]["profit_probability_exact"] = "0." + "4" + "9" * 500
        high[0]["profit_probability_exact"] = "0.5" + "0" * 499 + "1"
        with localcontext(prec=3) as ctx:
            ctx.traps[Inexact] = True
            r = rank([low, high])
        self.assertEqual((r["roc_auc"], r["average_precision"], r["tied_pairs"]), (0, .5, 0))
        self.assertEqual((r["positive_calls"], r["correct_positive_calls"]), (1, 0))

    def test_empty_and_one_class_samples_withhold_both_ranking_scores(self):
        for rows in ([], [offer(None, True)], [offer(.6, False)], [offer(.1, True)]):
            r = rank(rows)
            for key in ("roc_auc", "within_date_auc", "average_precision", "ap_minus_prevalence",
                        "balanced_accuracy_pct"):
                self.assertIsNone(r[key])
            self.assertEqual(r["pairs"], 0)
            json.dumps(r, allow_nan=False)

    def test_transfer_uses_direction_scores_and_cash_outcomes_on_their_own_support(self):
        rows = [offer(.8, True, rose=False, direction=.2), offer(.2, False, rose=True, direction=.9),
                offer(None, True, rose=False), offer(.9, True, rose=False),
                (estimate_pair(), {"status": "unresolved"}, None),
                (estimate_pair(), {"status": "unfilled"}, None)]
        report = summarize(rows)
        cash = report["profit_forecast"]["ranking"]
        direction = report["sale_rise_forecast"]["ranking"]
        transfer = report["profit_by_direction"]
        self.assertEqual((cash["roc_auc"], direction["roc_auc"], transfer["roc_auc"]), (1, 1, 0))
        self.assertEqual((cash["positive_abstentions"], direction["positive_abstentions"],
                          transfer["positive_abstentions"]), (1, 0, 2))
        self.assertEqual((cash["scored"], direction["scored"], transfer["scored"]), (3, 2, 2))
        self.assertEqual((transfer["missed_positives"], transfer["correct_positive_calls"]), (1, 0))
        self.assertEqual(cash["all_positive_recall"], 2 / 3)
        self.assertNotIn("brier", transfer)

    def test_direct_pairs_and_recall_steps_agree_with_grouped_counts(self):
        for scores in product((.1, .5, .8), repeat=4):
            wins, losses = scores[:2], scores[2:]
            expected = sum((w > loss) + .5 * (w == loss) for w in wins for loss in losses) / 4
            ap = sum(sum(x >= w for x in wins) / sum(x >= w for x in scores) for w in wins) / 2
            r = rank(offer(score, i < 2) for i, score in enumerate(scores))
            self.assertEqual(r["roc_auc"], expected)
            self.assertAlmostEqual(r["average_precision"], ap)

    def test_compact_dates_must_be_real_and_match(self):
        for invalid in ("2025-02-29", "2025-2-3", 20250101, None):
            row = offer(.3, True)
            row[0]["signal_date"] = invalid
            with self.assertRaises(ValueError):
                rank([row])
        row = offer(.3, True, "2025-03-01")
        row[1]["signal_date"] = "2025-02-28"
        with self.assertRaises(ValueError):
            rank([row])

    def test_brief_summary_rejects_changed_pair_totals_scores_or_support(self):
        block = sample([(estimate_pair(), sale()), (estimate_pair(.2), sale(-1, -.1, False))])
        target = block["original"]["normal"]["all"]["profit_forecast"]["ranking"]
        for key, invalid in (("pairs", 0), ("scored", False), ("mixed_dates", 2), ("tied_pairs", 1),
                             ("specificity", .5), ("roc_auc", 0.), ("average_precision", float("nan")),
                             ("positive_abstentions", 1)):
            previous, target[key] = target[key], invalid
            with self.subTest(key=key), self.assertRaises(ValueError):
                _results(block, "normal", "original")
            target[key] = previous

    def test_live_summary_counts_signal_dates_even_with_no_details(self):
        case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create()
        summary = case.replay("--benchmark-summary", "--detail-limit", "0")
        self.assertFalse(summary["verified_accuracy"])
        seen = 0
        for group in summary["cases"]:
            for name in ("original", "latest"):
                view = group[name]
                for kind in ("direction", "profit"):
                    r = view[kind]["ranking"]
                    self.assertEqual(r["undated"], 0)
                    self.assertEqual(r["scored"], view[kind]["scored"])
                    self.assertNotIn("by_signal_year", r)
                    if r["scored"]:
                        seen += 1
                        self.assertGreater(r["scored_dates"], 0)
                self.assertEqual(view["profit_by_direction"]["scored"], view["direction"]["scored"])
        self.assertGreater(seen, 0)
