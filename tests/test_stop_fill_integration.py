"""An optional execution comparison must preserve the original forecast and cash account."""

import json
import unittest
from copy import deepcopy

from stock_pick_lab.horizon_benchmark import benchmark_summary
from stock_pick_lab.horizon_funding import FundingOptions
from tests import test_horizon_replay
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


class StopFillOptionTests(unittest.TestCase):
    def test_rejects_ambiguous_stress_or_non_boolean(self):
        for args in ({"stop_fill_review": True, "stop": "adverse"}, {"stop_fill_review": 1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                FundingOptions(**args)

    def test_companions_preserve_standard_and_adverse_cases_and_detail_invariance(self):
        view = market(fixture(count=272))
        batch = {i: [offer(view, i)] for i in (252, 255)}
        plain = compare(view, batch, grid=True)
        result = compare(view, batch, grid=True, stop_fill_review=True)
        hidden = compare(view, batch, grid=True, stop_fill_review=True, detail=0)
        self.assertNotIn("stop_fill_id", plain)
        self.assertNotEqual(result["comparison_id"], plain["comparison_id"])
        self.assertEqual(result["comparison_id"], hidden["comparison_id"])
        self.assertEqual(result["stop_fill_id"], hidden["stop_fill_id"])
        self.assertEqual(len(result["scenarios"]), 12)
        for old, case, compact in zip(plain["scenarios"], result["scenarios"], hidden["scenarios"], strict=True):
            self.assertEqual({k: case[k] for k in old}, old)
            if case["stop"] == "standard":
                self.assertEqual(case["stop_fill_review"], compact["stop_fill_review"])
                for method in ("original", "confirmed"):
                    self.assertEqual(case[method]["ledger_id"], case["stop_fill_review"][method]["standard"]["ledger_id"])
            else:
                self.assertNotIn("stop_fill_review", case)


class StopFillInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = case = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(case.doCleanups)
        case.setUp()
        case.create()

    def test_requires_funding_and_the_configured_historical_server(self):
        with self.assertRaisesRegex(ValueError, "funded-horizons"):
            self.case.replay("--stop-fill-review")
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.case.invoke("serve", *self.case.inputs, "--as-of", self.case.demo["as_of"],
                             "--funded-horizons", "--stop-fill-review")

    def test_stop_fill_demo_has_opening_gaps_and_later_stops(self):
        sample = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        sample.create("stop-fills")
        self.assertEqual(sample.demo["stop_sessions"], {"intraday": "2025-07-11", "opening_gap": "2025-08-08"})
        brief = sample.replay("--funded-horizons", "--stop-fill-review", "--benchmark-summary")
        self.assertTrue(brief["synthetic"])
        self.assertFalse(brief["verified_accuracy"])
        swing = [case["stop_fill_review"] for case in brief["accounts"]["cases"] if case["horizon"] == "swing"]
        self.assertEqual(len(swing), 2)
        for case in swing:
            self.assertTrue(case["complete"])
            self.assertEqual(case["standard"]["stop_counts"], {"gap": 3, "at_open": 0, "intraday": 2})
            self.assertEqual(case["bridge"]["affected"], 2)
            self.assertLess(float(case["bridge"]["direct"]["net_change"]), 0)
            self.assertNotEqual(float(case["bridge"]["downstream"]["net_change"]), 0)
            self.assertGreater(case["max_drawdown_change_pp"], 0)

    def test_released_and_full_studies_have_independent_verified_comparisons(self):
        args = ("--funded-horizons", "--release-before", "2025-12-25", "--detail-limit", "0")
        ref = self.case.replay(*args)
        report = self.case.replay(*args, "--stop-fill-review")
        self.assertNotEqual(report["evidence_id"], ref["evidence_id"])
        for account in ("swing", "positional"):
            self.assertEqual(report[account], ref[account])
        for group in (report, report["release_review"]):
            funded = group["funded"]
            self.assertEqual(len(funded["scenarios"]), 4)
            for scenario in funded["scenarios"]:
                self.assertFalse(scenario["stop_fill_review"]["verified_accuracy"])
        brief = benchmark_summary(report)
        self.assertEqual(brief, self.case.replay(*args, "--stop-fill-review", "--benchmark-summary"))
        cases = brief["accounts"]["cases"]
        self.assertEqual(len(cases), 4)
        for row, case in zip(cases, report["funded"]["scenarios"], strict=True):
            self.assertEqual(row["stop_fill_review"], case["stop_fill_review"]["original"])
            self.assertNotIn("last_events", json.dumps(row))
        changed = deepcopy(report)
        changed["funded"]["scenarios"][0]["stop_fill_review"]["original"]["net_change"] = "12345"
        with self.assertRaises(ValueError):
            benchmark_summary(changed)
        changed = deepcopy(report)
        del changed["funded"]["scenarios"][-1]["stop_fill_review"]
        with self.assertRaises(ValueError):
            benchmark_summary(changed)
        changed = deepcopy(report)
        del changed["funded"]["scenarios"][0]["stop_fill_review"]["digest"]
        with self.assertRaises(ValueError):
            benchmark_summary(changed)
