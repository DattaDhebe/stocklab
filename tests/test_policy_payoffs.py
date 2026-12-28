"""Policy costs, fixed forecasts and separate outcome counts on fictional trials."""

import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab import validation
from tests.test_validation import day, example, pending


def trial_with_ties(venue="XNAS"):
    trial = example(venue)
    for i, row in enumerate(trial["rows"]):
        if row["date"] < day(60):
            continue
        if row["date"] < day(80):
            # The policy wins earn one quarter of the average loss.
            row.update(probability=0.8, net=0.02 if i % 2 else -0.08,
                       double_net=0.01 if i % 2 else -0.09)
        else:
            p = (0.8, 0.9, 0.95, 0.54, 0.55)[i % 5]
            row.update(probability=p, net=0.01 if i % 2 else 0, double_net=0 if i % 2 else -0.01)
    return trial


class PayoffTests(unittest.TestCase):
    def test_reprice_same_positive_subset_and_distinguish_cash_from_predictions(self):
        for venue in ("XNAS", "XLON", "NSE", "XTKS", "XHKG"):
            trial = trial_with_ties(venue)
            result = validation.review_trial(trial)
            normal, stress = (result["outer"][field]["policy_payoffs"] for field in ("net", "double_net"))
            self.assertEqual((normal["completed"], normal["supported"], normal["below_cutoff"],
                              normal["unsupported"], normal["unfilled"]), (80, 48, 16, 16, 0))
            self.assertEqual((normal["positive"], normal["zero"], normal["negative"]), (32, 16, 0))
            self.assertEqual((stress["positive"], stress["zero"], stress["negative"]), (16, 16, 16))
            self.assertEqual(normal["bands"][4]["break_even_probability"], 0.8)
            self.assertEqual(stress["bands"][4]["break_even_probability"], 0.9)
            self.assertIsNone(normal["bands"][2]["break_even_probability"])
            fixed = normal["realized"]["positive"]
            self.assertEqual((fixed["wins"], fixed["flat"], fixed["losses"]), (16, 16, 0))
            self.assertEqual(fixed["mean_return"], 0.005)
            self.assertEqual(fixed["hit_rate_pct"], 50)
            self.assertEqual(fixed["double_cost"]["wins"], 0)
            self.assertEqual(fixed["double_cost"]["mean_return"], -0.005)
            self.assertEqual(fixed["double_cost"]["completed"], 32)
            self.assertEqual(fixed["double_cost"]["wins_lost"], 16)
            self.assertNotIn("double_cost", stress["realized"]["positive"])
            self.assertEqual(stress["realized"]["negative"]["losses"], 8)
            self.assertEqual(normal["realized"]["zero"]["wins"], 8)
            self.assertIsNone(normal["realized"]["negative"]["mean_return"])
            self.assertFalse(result["automatic_promotion"])
            trial["rows"].reverse()
            self.assertEqual(result, validation.review_trial(trial))
            json.dumps(result, allow_nan=False)

    def test_policy_is_frozen_when_outer_outcomes_change_or_never_fill(self):
        trial = trial_with_ties()
        original = validation.review_trial(trial)["outer"]["net"]["policy_payoffs"]
        for row in trial["rows"]:
            if row["date"] >= day(80):
                row.update(net=-0.2, double_net=-0.21)
        revised = validation.review_trial(trial)["outer"]["net"]["policy_payoffs"]
        self.assertEqual(original["bands"], revised["bands"])
        self.assertEqual(revised["positive"], original["positive"])
        self.assertEqual(revised["realized"]["positive"]["wins"], 0)
        trial["rows"][-3].update(state="unfilled", net=None, double_net=None)
        # Retain the 300 completed observations required by the support check.
        trial["rows"].insert(0, dict(trial["rows"][0], ticker="XNAS:FIRST"))
        review = validation.review_trial(trial)["outer"]["net"]["policy_payoffs"]
        self.assertEqual((review["positive"], review["completed"], review["unfilled"]), (31, 79, 1))
        pending(trial["rows"][-2])
        self.assertIsNone(validation.review_trial(trial)["outer"])

    def test_strict_comparison_either_side_of_a_displayed_threshold(self):
        trial = trial_with_ties()
        for row in trial["rows"]:
            if row["date"] >= day(80):
                row["probability"] = math.nextafter(.9, 1) if row["ticker"].endswith("0") else math.nextafter(.9, 0)
        result = validation.review_trial(trial)["outer"]["double_net"]["policy_payoffs"]
        self.assertEqual((result["positive"], result["negative"], result["zero"]), (40, 40, 0))

    def test_prior_checkpoint_rescored_once_without_rewriting_history_or_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "trial.json", Path(tmp) / "scores.json"
            trial = trial_with_ties()
            source.write_text(json.dumps(trial))
            first = validation.review_file(source, checkpoint)
            saved = json.loads(checkpoint.read_bytes())
            saved.pop("checksum")
            saved.pop("scoring_version", None)
            validation._save(checkpoint, saved)
            revised = validation.review_file(source, checkpoint)
            self.assertFalse(revised["reused"])
            self.assertEqual(revised["evidence_id"], first["evidence_id"])
            self.assertEqual(revised["matured"], 0)
            archive = json.loads(checkpoint.read_bytes())
            self.assertEqual(archive["history"][:-1], saved["history"])
            self.assertEqual(archive["history"][-1]["scores"]["net"]["positive_expectancy"], 32)
            with patch("stock_pick_lab.validation.review_trial", side_effect=AssertionError):
                self.assertTrue(validation.review_file(source, checkpoint)["reused"])
            self.assertEqual(json.loads(checkpoint.read_bytes()), archive)

    def test_unknown_scoring_method_never_overwrites_a_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "trial.json", Path(tmp) / "review.json"
            trial = trial_with_ties()
            source.write_text(json.dumps(trial))
            validation.review_file(source, checkpoint)
            saved = json.loads(checkpoint.read_bytes())
            saved.pop("checksum")
            validation._save(checkpoint, {**saved, "scoring_version": "future-method"})
            original = checkpoint.read_bytes()
            with self.assertRaisesRegex(ValueError, "scoring version"):
                validation.review_file(source, checkpoint)
            self.assertEqual(checkpoint.read_bytes(), original)
            self.assertFalse(checkpoint.with_suffix(".json.lock").exists())

    def test_fictional_trial_can_be_reviewed_without_a_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, venue in (("us", "XNAS"), ("uk", "XLON"), ("india", "NSE"), ("japan", "XTKS")):
                path = Path(tmp) / (name + ".json")
                validation.write_trial_demo(path, name)
                original = path.read_bytes()
                report = validation.review_manifest(path)
                self.assertEqual((report["exchange"], report["kind"]), (venue, "synthetic"))
                self.assertEqual(report["status"], "diagnostic_only")
                self.assertTrue(report["outer"]["net"]["policy_payoffs"]["zero"])
                self.assertFalse(report["probability_available"])
                with self.assertRaises(FileExistsError):
                    validation.write_trial_demo(path, name)
                self.assertEqual(path.read_bytes(), original)
            self.assertEqual(len(list(Path(tmp).iterdir())), 4)
