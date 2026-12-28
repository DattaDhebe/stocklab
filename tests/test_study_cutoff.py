"""Contrast witnessed decisions at their scheduled fifth close with later revisions."""

import json
import unittest
from unittest.mock import patch

from stock_pick_lab.archive import review_archive
from stock_pick_lab.evidence import load_evidence
from tests import test_study
from tests.test_evidence import fixture


@unittest.skipUnless(test_study.Ed25519PrivateKey, "Install the witness extra")
class StudyCutoffTests(unittest.TestCase):
    def study(self, source=fixture):
        case = test_study.StudyTests()
        self.addCleanup(case.doCleanups)
        with patch.object(test_study, "fixture", source):
            case.setUp()
        return case

    def test_corrections_after_the_first_due_date_move_only_the_later_valuation(self):
        case = self.study()
        original = case.review()
        # The first exit coincides with the second signal. Neither decision
        # can know tomorrow's price correction for the stock or the benchmark.
        for bar in case.data["bars"][516:518]:
            case.data["bars"].append(dict(bar, close=120, low=119, revision=1,
                                          received_at=case.data["sessions"][259]["open"]))
        case.evidence.write_text(json.dumps(case.data), encoding="utf-8")
        market = load_evidence(case.evidence, case.days[-1]).market(selector="full")
        report = case.review(market=market, paths=case.paths[::-1])
        historical = review_archive(market, case.paths, scheduled=True)
        self.assertNotIn("due_date_comparison", historical)
        self.assertEqual(historical["schedule_comparison"], report["schedule_comparison"])
        self.assertEqual(report["normal"]["picks"]["wins"], 1)
        self.assertFalse(report["verified_forward"] or report["verified_accuracy"])
        due = report["due_date_comparison"]
        self.assertEqual(due["cutoff"], "scheduled_fifth_decision")
        self.assertEqual(due["windows"], 2)
        self.assertEqual(due["archive_id"], original["archive_id"])
        self.assertNotEqual(due["evidence_id"], original["due_date_comparison"]["evidence_id"])
        self.assertEqual(due, case.review(market=market)["due_date_comparison"])
        self.assertEqual(due["normal"]["top_3"]["wins"], 2)
        for cost in ("normal", "doubled"):
            with self.subTest(cost=cost):
                frozen = original["schedule_comparison"][cost]
                self.assertEqual(due[cost], {k: v for k, v in frozen.items() if k != "shared_cash"})
                self.assertNotEqual(due[cost]["benchmark"], report["schedule_comparison"][cost]["benchmark"])

    def test_late_first_receipts_leave_the_due_window_unknown_for_all_matched_controls(self):
        def delayed(*args, **kwargs):
            data = fixture(*args, **kwargs)
            for row in data["bars"][514:516]:
                row["received_at"] = data["sessions"][259]["open"]
            return data

        report = self.study(delayed).review()
        for cost in ("normal", "doubled"):
            with self.subTest(cost=cost):
                later = report["schedule_comparison"][cost]
                self.assertEqual(later["top_3"]["completed"], 1)
                self.assertEqual(later["benchmark"]["complete_windows"], 2)
                due = report["due_date_comparison"][cost]
                for label in ("outcomes", "controls", "benchmark"):
                    self.assertIn(f"{cost}_due_incomplete_{label}", report["limitations"])
                self.assertEqual(due["top_3"]["unresolved"], 1)
                self.assertEqual(due["eligible_pool"]["unresolved"], 1)
                self.assertIsNone(due["top_3"]["hit_rate_pct"])
                self.assertIsNone(due["benchmark"]["total_return_pct"])
                self.assertEqual(due["benchmark"]["complete_windows"], 1)
                for control in ("eligible_pool", "cash", "trend_3", "random_3", "benchmark"):
                    paired = due["comparisons"]["top_3"][control]
                    self.assertEqual((paired["matched_windows"], paired["excluded_windows"]), (1, 1))
                    self.assertEqual(paired["paired"]["reason"], "missing_pair")
                    self.assertIsNone(paired["paired"]["blocks"])
