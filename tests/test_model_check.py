"""The numerical check generates one fixed artificial market in memory."""

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from unittest.mock import patch

from stock_pick_lab import model_check


class SyntheticModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = model_check._fixture()
        with patch.object(model_check, "_fixture", return_value=deepcopy(cls.fixture)):
            cls.report = model_check.run()

    def test_support_and_control_scores(self):
        report = self.report
        self.assertEqual(report["status"], "synthetic_regression_only")
        self.assertFalse(report["probability_available"])
        self.assertFalse(report["automatic_promotion"])
        self.assertFalse(report["holdout_loaded"])
        self.assertGreaterEqual(report["support"]["completed"], 300)
        self.assertGreaterEqual(report["support"]["distinct_dates"], 120)
        self.assertGreaterEqual(report["support"]["cohort_span_days"], 1095)
        self.assertGreater(report["support"]["purged_dates"], 0)
        self.assertEqual(set(report["scores"]), {"logistic", "trend", "constant"})
        self.assertEqual(len({s["forecast_id"] for s in report["scores"].values()}), 3)
        for metrics in report["scores"].values():
            for scenario in ("net", "double_net"):
                self.assertGreater(metrics[scenario]["log_loss"], 0)
                self.assertTrue(0 < metrics[scenario]["brier"] < 1)
                self.assertLessEqual(metrics[scenario]["positive_expectancy"],
                                     metrics[scenario]["policy_supported"])
        json.dumps(report, allow_nan=False)

    def test_fixed_fixture_numeric_regression(self):
        scores = self.report["scores"]
        self.assertEqual(self.report["support"]["purged_dates"], 3)
        self.assertEqual(self.report["partitions"]["outer_test"]["completed"], 259)
        self.assertAlmostEqual(scores["constant"]["net"]["brier"], 0.24720664423, places=9)
        self.assertAlmostEqual(scores["trend"]["net"]["brier"], 0.24071000190, places=9)
        self.assertAlmostEqual(scores["logistic"]["net"]["brier"], 0.24064980555, places=9)
        self.assertAlmostEqual(scores["logistic"]["double_net"]["log_loss"], 0.69510712904, places=9)

    def test_cost_stress_reprices_the_original_lot(self):
        fills = []
        replay = model_check._fill

        def capture(*args):
            fill = replay(*args)
            fills.append((fill.ticker, fill.quantity, fill.reason, fill.day))
            return fill

        with patch.object(model_check, "_fill", side_effect=capture):
            trial, _ = model_check._fixture()
        self.assertEqual(len(fills), 2 * len(trial["rows"]))
        self.assertEqual(sum(a != b for a, b in zip(fills[::2], fills[1::2], strict=True)), 0)

    def test_outer_outcomes_cannot_change_fitted_or_calibrated_scores(self):
        trial, features = deepcopy(self.fixture)
        for row in trial["rows"]:
            if row["date"] >= trial["starts"]["outer_test"]:
                row["net"] = row["double_net"] = 0
        with patch.object(model_check, "_fixture", return_value=(trial, features)):
            changed = model_check.run()
        for name, scores in self.report["scores"].items():
            newer = changed["scores"][name]
            self.assertEqual(scores["forecast_id"], newer["forecast_id"])
            self.assertEqual(scores["net"]["positive_expectancy"], newer["net"]["positive_expectancy"])
            self.assertNotEqual(scores["net"]["log_loss"], newer["net"]["log_loss"])

    def test_no_external_input_or_threshold_override(self):
        with self.assertRaises(TypeError):
            model_check.run(self.fixture)
        proc = subprocess.run([sys.executable, "-B", "-m", "stock_pick_lab.model_check",
                               "--manifest", "ignored.json"], text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        for override in ({"kind": "historical"}, {"rows": []}):
            manifest, features = deepcopy(self.fixture)
            manifest.update(override)
            with (patch.object(model_check, "_fixture", return_value=(manifest, features)),
                  self.assertRaises(ValueError)):
                model_check.run()
