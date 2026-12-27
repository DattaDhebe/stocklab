"""Known completed outcomes for the paired probability audit."""

import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta
from math import log
from unittest.mock import patch

from stock_pick_lab.stop_metrics import stop_scores
from stock_pick_lab.validation import paired_uncertainty

_START = date(2020, 1, 6)


def scores(control=(.5, .5), with_stop=(.75, .75), prior=(.4, .6)):
    return {name: {"sale_rise_probability": rise, "profit_probability": profit}
            for name, (rise, profit) in (("control", control), ("with_stop", with_stop), ("prior", prior))}


class StopScoreTests(unittest.TestCase):
    def test_sale_and_date_weighting_can_reverse_the_apparent_improvement(self):
        rows = [(_START, True, True, scores()), (_START, True, True, scores()),
                (_START + timedelta(days=1), False, False, scores())]
        report = stop_scores(rows)
        self.assertEqual((report["sales"], report["dates"]), (3, 2))
        for key in ("profit", "sale_rise"):
            result = report[key]
            baseline = result["control"]
            self.assertEqual((baseline["scored"], baseline["correct"]), (3, 2))
            self.assertEqual((baseline["positive_calls"], baseline["correct_positive_calls"]), (3, 2))
            self.assertEqual((baseline["precision"], baseline["recall"], baseline["accuracy"]), (2 / 3, 1, 2 / 3))
            self.assertEqual(baseline["brier"], .25)
            self.assertAlmostEqual(baseline["log_loss"], -log(.5))
            self.assertEqual(result["with_stop"]["brier"], 11 / 48)
            self.assertEqual(result["with_stop"]["equal_date_brier"], .3125)
            delta = result["with_stop_minus_control"]
            self.assertAlmostEqual(delta["brier"], -1 / 48)
            self.assertEqual(delta["equal_date_brier"], .0625)
            self.assertEqual(delta["paired"]["mean_excess"], .0625)
            self.assertEqual(delta["paired"]["reason"], "insufficient_dates")
        json.dumps(report, allow_nan=False)

    def test_price_decline_with_positive_net_does_not_relabel_or_drop_either_forecast(self):
        rows = [(_START, False, True, scores((.1, .1), (.9, .8), (0, 1)))]
        before = deepcopy(rows)
        report = stop_scores(rows)
        self.assertEqual(rows, before)
        self.assertEqual(report["wins_without_rise"], 1)
        self.assertAlmostEqual(report["sale_rise"]["control"]["brier"], .01)
        self.assertAlmostEqual(report["sale_rise"]["with_stop"]["brier"], .81)
        self.assertAlmostEqual(report["profit"]["control"]["brier"], .81)
        self.assertAlmostEqual(report["profit"]["with_stop"]["brier"], .04)
        self.assertEqual(report["sale_rise"]["prior"]["accuracy"], 1)
        self.assertEqual(report["profit"]["prior"]["accuracy"], 1)
        self.assertIsNone(report["sale_rise"]["with_stop"]["recall"])
        self.assertIsNone(report["profit"]["control"]["precision"])

    def test_unclipped_brier_and_clipped_log_loss_at_probability_endpoints(self):
        report = stop_scores([(_START, True, False, scores((1, 1), (0, 0), (1, 0)))])
        for name, model in (("sale_rise", "with_stop"), ("profit", "control")):
            result = report[name][model]
            self.assertEqual(result["brier"], 1)
            self.assertEqual(result["log_loss"], -log(1e-15))
            self.assertEqual(report[name]["prior"]["log_loss"], 0)
            self.assertEqual(result["correct"], 0)

    def test_distinct_sessions_in_chronological_order_drive_one_bootstrap_for_identical_deltas(self):
        rows, daily = [], []
        for i in range(80):
            day = _START + timedelta(days=i)
            rose = i % 13 < 4
            rows.extend([(day, rose, rose, scores())] * (i % 3 + 1))
            daily.append((.75 - rose) ** 2)
        expected = paired_uncertainty(daily, [.25] * 80)
        with patch("stock_pick_lab.stop_metrics.paired_uncertainty", wraps=paired_uncertainty) as paired:
            report = stop_scores(tuple(rows[::2] + rows[1::2]))
            self.assertEqual(paired.call_count, 1)
        self.assertEqual(report, stop_scores(rows[::-1]))
        self.assertEqual(report["dates"], 80)
        for target in ("profit", "sale_rise"):
            self.assertEqual(report[target]["with_stop_minus_control"]["paired"], expected)

    def test_empty_is_a_count_without_rates_or_confidence_intervals(self):
        report = stop_scores([])
        self.assertEqual((report["sales"], report["dates"], report["wins_without_rise"]), (0, 0, 0))
        for target in ("sale_rise", "profit"):
            for model in ("prior", "control", "with_stop"):
                row = report[target][model]
                self.assertEqual(row["scored"], 0)
                for field in ("precision", "recall", "accuracy", "log_loss", "brier", "equal_date_brier"):
                    self.assertIsNone(row[field])
            change = report[target]["with_stop_minus_control"]
            self.assertIsNone(change["equal_date_brier"])
            self.assertIsNone(change["brier"])
            self.assertIsNone(change["paired"]["blocks"])

    def test_invalid_probabilities_types_or_unmatched_pairs_fail_the_entire_cohort(self):
        valid = (_START, True, True, scores())
        for invalid in (("2020-01-06", True, True, scores()), (datetime(2020, 1, 6), True, True, scores()),
                        (_START, 1, True, scores()), (_START, True, 0, scores()), (_START, True),
                        (_START, True, False, None), (_START, True, False, {**scores(), "other": {}})):
            with self.subTest(row=invalid), self.assertRaises(ValueError):
                stop_scores([valid, invalid])
        for key in ("prior", "control", "with_stop"):
            for bad in (True, None, -1e-10, 1.01, float("nan"), float("inf"), "0.6"):
                row = scores()
                row[key]["sale_rise_probability"] = bad
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    stop_scores([(_START, True, False, row)])
            for bad in (None, {}, {"profit_probability": .4}, {**scores()[key], "extra": .7}):
                with self.assertRaises(ValueError):
                    stop_scores([(_START, True, False, {**scores(), key: bad})])
        for score in (scores(control=(.1, .2)), scores(with_stop=(.2, .3))):
            with self.assertRaises(ValueError):
                stop_scores([(_START, True, False, score)])
        for invalid in (None, "bad", {}, []):
            with self.assertRaises(ValueError):
                stop_scores([invalid])
        for invalid in (None, "", b"", {}):
            with self.assertRaises(ValueError):
                stop_scores(invalid)
