"""Fictional research cohorts. No network, real forecasts or fitted parameters."""

import json
import math
import tempfile
import unittest
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab.validation import (
    _save,
    paired_uncertainty,
    review_file,
    review_trial,
)


def day(index):
    return (date(2019, 1, 1) + timedelta(days=index * 10)).isoformat()


def example(exchange="XTKS"):
    rows = []
    for index in range(120):
        for listing in range(3 if 20 <= index < 80 else 2):
            rows.append({
                "date": day(index), "ticker": f"{exchange}:00{listing}",
                "probability": 0.75 if index >= 60 else None,
                "state": "completed", "end": day(index + 0.6), "known": day(index + 0.7),
                "net": 0.01 if listing == 0 else 0, "double_net": -0.01,
            })
    return {
        "format": 1, "trial": "example", "model": "external-v1", "policy": "fixed-v1",
        "source": "fixture-v1", "kind": "synthetic", "exchange": exchange,
        "horizon_sessions": 5, "registered_on": day(-1), "as_of": day(120),
        "starts": {"fit": day(0), "calibration": day(40), "policy": day(60),
                   "outer_test": day(80), "holdout": day(130)},
        "rows": rows,
    }


def pending(row):
    row.update(state="unresolved", net=None, double_net=None, end=None, known=None)


class TrialTests(unittest.TestCase):
    def test_supported_break_even_is_never_positive_expectancy(self):
        for venue in ("NSE", "XNAS", "XLON", "XTKS"):
            with self.subTest(venue=venue):
                trial = example(venue)
                for row in trial["rows"]:
                    if row["probability"] is not None:
                        row.update(probability=0.8)
                        row["net"] = row["double_net"] = 0.02 if row["ticker"].endswith("0") else -0.08
                outer = review_trial(trial)["outer"]
                for field in ("net", "double_net"):
                    # p = 4/5 and a non-win costs exactly four wins.
                    self.assertEqual(outer[field]["policy_supported"], 80)
                    self.assertEqual(outer[field]["positive_expectancy"], 0)
                    self.assertEqual(outer[field]["wins"], 40)
                json.dumps(outer, allow_nan=False)

    def test_payoff_sign_uses_equal_dates_and_unrounded_payoffs(self):
        trial = example()
        for row in list(trial["rows"]):
            if row["probability"] is not None:
                row.update(probability=0.8)
            if day(60) <= row["date"] < day(80):
                gain = 0.01 if row["date"] < day(70) else 0.03
                row["net"] = row["double_net"] = gain if row["ticker"].endswith("0") else -0.08
                if row["date"] >= day(70):
                    # Twice as many observations on each larger-gain date.
                    trial["rows"].append(dict(row, ticker=row["ticker"] + "B"))
        price = next(r for r in trial["rows"] if r["date"] == day(60) and r["net"] > 0)
        for move, expected in ((0.009999999999999998, 0), (0.01, 0), (0.010000000000000002, 80)):
            with self.subTest(move=move):
                price.update(net=move, double_net=0.009999999999999998)
                outer = review_trial(trial)["outer"]
                self.assertEqual(outer["net"]["positive_expectancy"], expected)
                self.assertEqual(outer["double_net"]["positive_expectancy"], 0)

    def test_reported_bin_means_keep_frozen_probabilities_on_their_side_of_each_cutoff(self):
        for index in range(1, 5):
            edge = index / 5
            for p, band in ((math.nextafter(edge, 0), index - 1), (edge, index)):
                with self.subTest(p=p):
                    trial = example()
                    for row in trial["rows"]:
                        if row["probability"] is not None:
                            row["probability"] = p
                    bins = review_trial(trial)["outer"]["net"]["bins"]
                    self.assertEqual(bins[band]["completed"], 80)
                    self.assertEqual(bins[band]["mean_probability"], p)

    def test_brier_gap_against_exact_fitting_rate_survives_identical_displays(self):
        trial = example()
        for row in list(trial["rows"]):
            if row["date"] < day(20) and row["net"] == 0:
                trial["rows"].append(dict(row, ticker="XTKS:002"))
            if row["date"] >= day(80):
                row["probability"] = 0.3333333333333333
        # The fit wins once in every three fills. Every outer date has
        # one win and one non-win under normal fees, and two stressed losses.
        outer = review_trial(trial)["outer"]
        c, p = Fraction(1, 3), Fraction("0.3333333333333333")
        self.assertEqual(outer["fit_rate"], float(p))
        self.assertEqual(outer["net"]["vs_fit_rate"]["mean_excess"], float((p - c) * (p + c - 1)))
        self.assertEqual(outer["double_net"]["vs_fit_rate"]["mean_excess"], float((p - c) * (p + c)))

        # +0.24 and nearly -0.24 display as equal magnitudes on two dates.
        # The other dates match the new baseline exactly.
        for row in trial["rows"]:
            if row["date"] < day(40) and row["ticker"].endswith("2"):
                row["net"] = 0.01 if row["date"] < day(20) else 0
            if row["date"] >= day(80):
                row["probability"] = {day(80): 0.7, day(81): 0.10000000000000002}.get(row["date"], 0.5)
        outer = review_trial(trial)["outer"]
        self.assertEqual(outer["fit_rate"], 0.5)
        remainder = (Fraction("0.10000000000000002")**2 - Fraction(1, 100)) / 40
        self.assertEqual(outer["double_net"]["vs_fit_rate"]["mean_excess"], float(remainder))

    def test_doubled_cost_check_uses_the_same_decimal_values_as_the_payoff(self):
        trial = example()
        # A mixed integer and float comparison uses the nearest binary
        # representation of 1e23, below the amount published in JSON.
        trial["rows"][-1].update(net=10**23 - 1, double_net=1e23)
        with self.assertRaisesRegex(ValueError, "Doubling costs"):
            review_trial(trial)
        trial["rows"][-1].update(net=1e23, double_net=10**23)
        self.assertEqual(review_trial(trial)["status"], "diagnostic_only")

    def test_fitting_rate_uses_exact_date_weights_before_classifying_both_cost_cases(self):
        trial = example()
        trial["starts"]["calibration"] = day(49)
        # Exactly one win and one non-win per fitting date. In binary floating
        # point, summing 49 copies of 1/98 can fall below the inclusive cutoff.
        trial["rows"] = [r for r in trial["rows"] if not (r["date"] < day(49) and r["ticker"] == "XTKS:002")]
        for row in list(trial["rows"]):
            if row["date"] >= day(80):
                row["net"] = 0.01
                trial["rows"].append(dict(row, ticker=row["ticker"] + "B"))
        outer = review_trial(trial)["outer"]
        self.assertEqual(outer["fit_rate"], 0.5)
        self.assertTrue(outer["fit_predicts_win"])
        self.assertEqual(outer["net"]["classification"]["fit_rate_accuracy_pct"], 100)
        self.assertEqual(outer["double_net"]["classification"]["fit_rate_accuracy_pct"], 0)
        json.dumps(outer, allow_nan=False)

        # Unequal date sizes now give 1/2 - 1/118261268786360700. The displayed
        # rate still rounds to 0.5, but the comparison must predict a non-win.
        for i, offset in enumerate((-1, 8, -28, 56, -70, 56, -28, 8, -1)):
            template = next(r for r in trial["rows"] if r["date"] == day(i))
            for j in range(149 + i + offset):
                trial["rows"].append(dict(template, ticker=f"XTKS:WIN{j}", net=0.01))
            for j in range(149 + i - offset):
                trial["rows"].append(dict(template, ticker=f"XTKS:FLAT{j}", net=0))
        outer = review_trial(trial)["outer"]
        self.assertEqual(outer["fit_rate"], 0.5)
        self.assertFalse(outer["fit_predicts_win"])
        self.assertEqual(outer["net"]["classification"]["fit_rate_accuracy_pct"], 0)
        self.assertEqual(outer["double_net"]["classification"]["fit_rate_accuracy_pct"], 100)

    def test_correctly_predicting_nonwins_cannot_raise_the_hit_rate(self):
        for venue in ("XNAS", "XLON", "XTKS", "NSE"):
            trial = example(venue)
            for row in trial["rows"]:
                if row["date"] >= day(80):
                    row["probability"] = 0.1
            outer = review_trial(trial)["outer"]
            stressed = outer["double_net"]
            self.assertEqual(stressed["hit_rate_pct"], 0)
            self.assertEqual(stressed["classification"]["accuracy_pct"], 100)
            self.assertEqual(stressed["classification"]["true_nonwins"], 80)
            self.assertEqual(stressed["classification"]["predicted_wins"], 0)
            self.assertEqual(outer["net"]["classification"]["missed_wins"], 40)
            self.assertEqual(outer["net"]["classification"]["fit_rate_accuracy_pct"], 50)

    def test_forecast_ties_and_no_gain_are_distinct(self):
        trial = example()
        for row in trial["rows"]:
            if row["date"] >= day(80):
                row["probability"] = 0.5 if row["date"] < day(100) else 0.4
        report = review_trial(trial)["outer"]["net"]
        self.assertEqual(report["classification"], {
            "threshold": 0.5, "predicted_wins": 40, "true_wins": 20,
            "false_wins": 20, "missed_wins": 20, "true_nonwins": 20,
            "accuracy_pct": 50, "fit_rate_accuracy_pct": 50,
        })
        self.assertEqual(report["completed"], 80)

    def test_minimum_counts_and_cost_stress_for_same_forecasts(self):
        for venue in ("NSE", "XNAS", "XLON", "XTKS"):
            with self.subTest(venue=venue):
                result = review_trial(example(venue))
                self.assertEqual(result["status"], "diagnostic_only")
                self.assertFalse(result["probability_available"])
                self.assertFalse(result["automatic_promotion"])
                self.assertEqual(result["support"]["completed"], 300)
                base = result["outer"]["net"]
                self.assertEqual(base["hit_rate_pct"], 50)
                self.assertEqual(base["wins"], 40)
                self.assertEqual(base["hypothesis_pct"], 80)
                self.assertLess(base["wilson_95_pct"][1], 80)
                self.assertAlmostEqual(base["brier"], 0.3125)
                self.assertAlmostEqual(base["log_loss"], -math.log(0.75 * 0.25) / 2)
                self.assertEqual(base["bins"][3]["observed"], 0.5)
                self.assertEqual(base["bins"][3]["completed"], 80)
                self.assertEqual(base["policy_supported"], 80)
                self.assertEqual(result["outer"]["double_net"]["wins"], 0)
                self.assertEqual(result["outer"]["double_net"]["policy_supported"], 0)
                self.assertEqual(result["outer"]["double_net"]["brier"], 0.75**2)
                json.dumps(result, allow_nan=False)

    def test_equal_date_weight_and_unfilled_exclusion(self):
        manifest = example()
        row = manifest["rows"][-1]
        manifest["rows"].append({**row, "ticker": "XTKS:003", "net": 0.01})
        manifest["rows"].append({**row, "ticker": "XTKS:004", "state": "unfilled",
                                 "net": None, "double_net": None})
        result = review_trial(manifest)
        scores = result["outer"]["net"]
        self.assertEqual(result["support"]["unfilled"], 1)
        self.assertAlmostEqual(scores["hit_rate_pct"], 4100 / 81, places=5)
        self.assertAlmostEqual(scores["bins"][3]["observed"], (39 * 0.5 + 2 / 3) / 40)
        self.assertEqual(scores["vs_fit_rate"]["reason"], "missing_pair")

    def test_availability_purges_whole_date_and_counts_after_purge(self):
        manifest = example()
        manifest["rows"][0]["known"] = day(40)
        result = review_trial(manifest)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["support"]["purged_dates"], 1)
        self.assertEqual(result["support"]["completed"], 298)
        self.assertEqual(result["support"]["distinct_dates"], 119)
        self.assertIsNone(result["outer"])

    def test_missing_outcome_blocks_even_when_enough_others(self):
        manifest = example()
        row = {**manifest["rows"][0], "ticker": "XTKS:004"}
        pending(row)
        manifest["rows"].append(row)
        result = review_trial(manifest)
        self.assertEqual(result["support"]["unresolved"], 1)
        self.assertIn("unresolved", result["blockers"])
        self.assertIsNone(result["outer"])

    def test_independent_stage_floors_and_cohort_span(self):
        trial = example()
        trial["starts"]["calibration"] = day(59)
        self.assertIn("calibration_support", review_trial(trial)["blockers"])
        trial = example()
        for row in trial["rows"]:
            if day(40) <= row["date"] < day(60):
                row["net"] = 0
        self.assertIn("calibration_classes", review_trial(trial)["blockers"])
        trial = example()
        trial["rows"] = [row for row in trial["rows"] if row["date"] >= day(10)]
        self.assertIn("cohort_span_days", review_trial(trial)["blockers"])

    def test_invalid_data_never_counts_as_support(self):
        for patch_row in ({"ticker": "XLON:123"}, {"ticker": "XTKS:000"},
                          {"probability": True}, {"probability": -1}, {"probability": math.nan},
                          {"net": math.inf}, {"state": "unfilled"}, {"known": day(121)},
                          {"date": day(130)}, {"double_net": 1}, {"end": day(119)}):
            with self.subTest(patch_row=patch_row), self.assertRaises(ValueError):
                manifest = example()
                manifest["rows"][-1].update(patch_row)
                review_trial(manifest)
        for changes in ({"registered_on": day(80)}, {"as_of": day(130)},
                        {"horizon_sessions": 15}, {"format": True}, {"holdout_rows": []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                review_trial({**example(), **changes})

    def test_registration_must_be_visible_at_the_exchange_local_cutoff(self):
        for venue in ("XNAS", "XLON", "XTKS", "NSE"):
            with self.subTest(venue=venue):
                trial = example(venue)
                trial.update(as_of=day(50), registered_on=day(50))
                trial["rows"] = [row for row in trial["rows"] if row["known"] <= trial["as_of"]]
                self.assertEqual(review_trial(trial)["status"], "insufficient_evidence")
                trial["registered_on"] = day(50.1)
                with self.assertRaisesRegex(ValueError, "registration"):
                    review_trial(trial)

    def test_future_registration_never_creates_or_changes_a_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "source.json", Path(tmp) / "review.json"
            trial = dict(example(), as_of=day(50), registered_on=day(51), rows=[])
            source.write_text(json.dumps(trial))
            with self.assertRaisesRegex(ValueError, "registration"):
                review_file(source, checkpoint)
            self.assertFalse(checkpoint.exists())
            trial["as_of"] = day(51)
            source.write_text(json.dumps(trial))
            self.assertFalse(review_file(source, checkpoint)["reused"])
            previous = checkpoint.read_bytes()
            trial["registered_on"] = day(52)
            source.write_text(json.dumps(trial))
            with self.assertRaisesRegex(ValueError, "registration"):
                review_file(source, checkpoint)
            self.assertEqual(checkpoint.read_bytes(), previous)
            self.assertFalse((Path(tmp) / "review.json.lock").exists())

    def test_registration_must_also_cover_earlier_checkpoint_reviews(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "source.json", Path(tmp) / "review.json"
            trial = dict(example(), as_of=day(51), registered_on=day(51), rows=[])
            source.write_text(json.dumps(trial))
            review_file(source, checkpoint)
            saved = json.loads(checkpoint.read_bytes())
            saved.pop("checksum")
            # A previous version could have recorded a review before registration,
            # then advanced the cutoff on an empty update without adding a score.
            saved["history"][0]["as_of"] = day(50)
            for cutoff in (day(50), day(51)):
                with self.subTest(cutoff=cutoff):
                    _save(checkpoint, {**saved, "as_of": cutoff})
                    previous = checkpoint.read_bytes()
                    with self.assertRaisesRegex(ValueError, "registration"):
                        review_file(source, checkpoint)
                    self.assertEqual(checkpoint.read_bytes(), previous)

    def test_resume_maturation_and_reject_rewritten_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "source.json", Path(tmp) / "review.json"
            trial = example()
            pending(trial["rows"][-1])
            source.write_text(json.dumps(trial))
            first = review_file(source, checkpoint)
            self.assertFalse(first["reused"])
            previous = checkpoint.read_bytes()
            trial["rows"].reverse()
            source.write_text(json.dumps(trial))
            with patch("stock_pick_lab.validation.review_trial", side_effect=AssertionError):
                self.assertTrue(review_file(source, checkpoint)["reused"])
            self.assertEqual(previous, checkpoint.read_bytes())
            trial = example()
            trial["as_of"] = day(121)
            trial["rows"][-1]["known"] = day(121)
            source.write_text(json.dumps(trial))
            second = review_file(source, checkpoint)
            self.assertEqual(second["status"], "diagnostic_only")
            self.assertEqual(second["matured"], 1)
            self.assertEqual(len(json.loads(checkpoint.read_text())["history"]), 2)
            previous = checkpoint.read_bytes()
            for change in ({"probability": 0.1}, {"net": 0.015}, {"ticker": "XTKS:100"}):
                trial = example()
                trial["as_of"] = day(121)
                trial["rows"][-1].update(known=day(121), **change)
                source.write_text(json.dumps(trial))
                with self.assertRaises(ValueError):
                    review_file(source, checkpoint)
                self.assertEqual(previous, checkpoint.read_bytes())

    def test_corrupt_checkpoint_and_duplicate_fields_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "source.json", Path(tmp) / "review.json"
            source.write_text('{"format":1,"format":1}')
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                review_file(source, checkpoint)
            source.write_text(json.dumps(example()))
            checkpoint.write_text('{"unrelated":1}')
            with self.assertRaises(ValueError):
                review_file(source, checkpoint)
            self.assertEqual(checkpoint.read_text(), '{"unrelated":1}')

    def test_later_empty_review_closes_dates_to_backfills(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, checkpoint = Path(tmp) / "source.json", Path(tmp) / "review.json"
            trial = example()
            source.write_text(json.dumps(trial))
            review_file(source, checkpoint)
            trial["as_of"] = day(124)
            source.write_text(json.dumps(trial))
            with patch("stock_pick_lab.validation.review_trial", side_effect=AssertionError):
                self.assertTrue(review_file(source, checkpoint)["reused"])
            late = {**trial["rows"][-1], "date": day(123)}
            pending(late)
            trial["rows"].append(late)
            source.write_text(json.dumps(trial))
            with self.assertRaisesRegex(ValueError, "backfill"):
                review_file(source, checkpoint)


class BlockTests(unittest.TestCase):
    def test_date_aligned_deterministic_intervals(self):
        x = [i / 100 for i in range(80)]
        self.assertEqual(paired_uncertainty(x, x), paired_uncertainty(x, x))
        result = paired_uncertainty(x, [0] * len(x))
        self.assertEqual(result, paired_uncertainty(x, [0] * len(x)))
        self.assertEqual([b["length"] for b in result["blocks"]], [5, 10, 20])
        for b in result["blocks"]:
            self.assertLess(b["lower"], 0.395)
            self.assertGreater(b["upper"], 0.395)
        self.assertEqual(paired_uncertainty(x, x)["blocks"][0]["lower"], 0)

    def test_insufficient_or_unknown_pairs(self):
        self.assertIsNone(paired_uncertainty([0] * 79, [0] * 79)["blocks"])
        missing = paired_uncertainty([0] * 80, [0] * 79 + [None])
        self.assertIsNone(missing["mean_excess"])
        self.assertIsNone(missing["blocks"])
        for values in ([1, 2], [False], [math.inf]):
            with self.assertRaises(ValueError):
                paired_uncertainty([0], values)
