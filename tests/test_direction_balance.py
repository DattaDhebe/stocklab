"""Class diagnostics for known fifth-close labels on the original forecast population."""

import json
import unittest
from datetime import date
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.direction import review_direction
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.shortlist import _Directions, audit_shortlists, freeze_shortlists
from tests.test_direction import example
from tests.test_evidence import fixture


class DirectionBalanceTests(unittest.TestCase):
    def archive(self, trial):
        with TemporaryDirectory() as root:
            path = Path(root, "synthetic.json")
            path.write_text(json.dumps(trial), encoding="utf-8")
            return review_direction(path, recent_errors=True)

    def assert_counts(self, scores, expected):
        keys = ("true_positive", "false_positive", "true_negative", "false_negative")
        self.assertEqual(tuple(scores[key] for key in keys), expected)
        self.assertEqual(scores["known"], sum(expected))
        self.assertEqual(scores["correct"], expected[0] + expected[2])
        self.assertEqual(scores["missed_rises"], expected[3])

    def test_predicting_no_rises_can_be_accurate_while_missing_every_rise(self):
        series = _Directions()
        for state in ["rise"] * 2 + ["fall"] * 7 + ["flat", "unknown", "unfilled"]:
            series.add(.1, state)
        report = series.report(.5)
        for score in (report, report["non_rise"]):
            self.assert_counts(score, (0, 0, 8, 2))
            self.assertEqual(score["accuracy"], .8)
            self.assertEqual(score["accuracy_bounds"], [8 / 11, 9 / 11])
            self.assertIsNone(score["precision"])
            self.assertEqual((score["recall"], score["specificity"], score["balanced_accuracy"]), (0, 1, .5))
        self.assertEqual(report["non_rise"]["brier"], .2)
        self.assertNotEqual(report["brier"], report["non_rise"]["brier"])
        prior = report["prior"]
        self.assert_counts(prior, (2, 8, 0, 0))
        self.assertEqual((prior["precision"], prior["recall"], prior["specificity"]), (.2, 1, 0))
        self.assertEqual(prior["balanced_accuracy"], .5)
        self.assertEqual(report["negative_predictions"], 12)

    def test_one_class_or_no_observations_cannot_establish_balanced_accuracy(self):
        for state in ("rise", "fall", "flat", "unknown", "unfilled", None):
            with self.subTest(state=state):
                series = _Directions()
                if state:
                    series.add(.5, state)
                report = series.report(nextafter(.5, 0))
                for scores in (report, report["prior"], report["non_rise"]):
                    self.assertIsNone(scores["balanced_accuracy"])
                    if state != "rise":
                        self.assertIsNone(scores["recall"])
                    if state not in ("flat", "fall"):
                        self.assertIsNone(scores["specificity"])
                    if not scores["known"]:
                        self.assertIsNone(scores["precision"])
                        self.assertIsNone(scores["accuracy"])
                self.assertEqual(report["prior"]["missed_rises"], int(state == "rise"))
                self.assertEqual(report["missed_rises"], 0)

    def test_shortlist_missed_rises_exclude_abstentions_pending_and_unrecorded_sessions(self):
        data = fixture(count=221)
        day = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), day, None).market()
        schedule = {market.sessions[214]: None}
        for index, probability in ((199, .49), (204, None), (209, .5), (219, .3)):
            watch = market.candidates(index)
            scores = {watch[0]["ticker"]: probability}
            schedule[market.sessions[index]] = {"probabilities": scores, "shortlists": freeze_shortlists(watch, scores)}
        report = audit_shortlists(market, schedule)
        for name in ("all", "disjoint"):
            result = report[name]
            self.assertEqual(result["coverage"]["abstentions"], 1)
            self.assertEqual(result["coverage"]["pending_sessions"], 1)
            self.assertEqual(result["coverage"]["missed_sessions"], 1)
            for case in ("normal", "doubled"):
                arms = result["direction"][case]
                self.assert_counts(arms["scored"], (1, 0, 0, 1))
                self.assert_counts(arms["scored"]["non_rise"], (0, 0, 0, 2))
                self.assert_counts(arms["calls"], (1, 0, 0, 0))
                self.assertIsNone(arms["scored"]["balanced_accuracy"])
        self.assertFalse(report["verified_accuracy"])

    def test_archive_same_denominators_for_original_adjusted_and_constant_predictions(self):
        for venue in ("NSE", "XNAS", "XTKS", "XLON"):
            with self.subTest(venue=venue):
                data = example(venue)
                report = self.archive(data)
                for case, cells, balanced in (("base", (1, 1, 1, 1), .5), ("stress", (0, 2, 1, 1), 1 / 6)):
                    group = report["overall"][case]
                    comparison = report["recent_errors"]["primary"][case]
                    self.assertEqual(group, report["years"]["2025"][case])
                    for item in (group["model"], comparison["model"], comparison["adjusted_model"]):
                        self.assert_counts(item, cells)
                        self.assertEqual(item["balanced_accuracy"], balanced)
                    self.assertEqual(group["non_rise"], comparison["non_rise"])
                    rises = group["rises"]
                    self.assert_counts(group["non_rise"], (0, 0, 4 - rises, rises))
                    self.assert_counts(group["half"], (rises, 4 - rises, 0, 0))
                    self.assertEqual(group["non_rise"]["brier"], group["rise_rate"])
                    self.assertEqual(group["non_rise"]["balanced_accuracy"], .5)
                    self.assertEqual(group["half"]["balanced_accuracy"], .5)
                    self.assertIsNone(group["prior"]["accuracy"])
                    self.assertIsNone(comparison["adjusted_prior"]["balanced_accuracy"])

    def test_archive_unknown_and_failed_openings_never_create_false_negatives(self):
        data = example()
        data["rows"][3]["closes"][2] = None
        data["rows"][2]["open_ok"] = False
        group = self.archive(data)["overall"]["base"]
        self.assertEqual((group["unknown"], group["unfilled"]), (1, 1))
        self.assert_counts(group["model"], (1, 1, 0, 0))
        self.assert_counts(group["non_rise"], (0, 0, 1, 1))
        for key in ("model", "non_rise", "half"):
            self.assertEqual(group[key]["accuracy_bounds"], [1 / 3, 2 / 3])
        for row in data["rows"]:
            row["probability"] = None
        abstained = self.archive(data)["overall"]["base"]
        self.assertEqual(abstained["abstained"], 4)
        for key in ("model", "non_rise", "half"):
            self.assert_counts(abstained[key], (0, 0, 0, 0))
            self.assertIsNone(abstained[key]["accuracy"])
