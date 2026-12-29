"""Compare unlike success measures without changing the original sample."""

import asyncio
import json
import sys
import unittest
from copy import deepcopy
from importlib.util import find_spec

from stock_pick_lab.horizon_replay import _Vintage
from tests import test_horizon_replay


class HistoricalBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = c = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(c.doCleanups)
        c.setUp()
        c.create()
        cls.full = c.replay("--funded-horizons")

    def test_missing_price_is_neither_a_refusal_nor_a_zero_return(self):
        review = _Vintage()
        for status, reason, entry in (
            ("unresolved", "missing_session", None),
            ("unresolved", "actions_unknown", None),
            ("unresolved", "missing_session", 101.0),
            ("unfilled", "open_gap", None),
            ("completed", "stop", 101.0),
        ):
            order = {"status": status, "reason": reason, "entry": entry}
            review.include({}, {"coverage": {"complete": False, "reason": "missing_session"},
                                "session_gaps": [{"reasons": ["missing_session"]}],
                                "normal": order, "doubled": order})
        report = review.report()
        self.assertEqual(report["excluded_paths"], 5)
        for cost in ("normal", "doubled"):
            row = report[cost]["outcome_evidence"]
            self.assertEqual(row["excluded"]["unresolved_before_entry"], 2)
            self.assertEqual(row["excluded"]["unresolved_after_entry"], 1)
            self.assertEqual(row["excluded"]["missing_opening_session"], 1)
            self.assertEqual(row["excluded"]["before_entry_reasons"], {"missing_session": 1, "actions_unknown": 1})
            self.assertEqual(row["excluded"]["unfilled"], 1)
            self.assertEqual(row["excluded"]["completed"], 1)
            self.assertEqual(row["included"]["completed"], 0)
            self.assertIsNone(report[cost]["all"]["net_win_rate_pct"])

    def test_fictional_majority_class_accuracy_does_not_imply_profitable_picks(self):
        from stock_pick_lab.horizon_benchmark import benchmark_summary
        brief = benchmark_summary(self.full)
        self.assertEqual(brief, self.case.replay("--funded-horizons", "--benchmark-summary", "--detail-limit", "0"))
        self.assertTrue(brief["synthetic"])
        self.assertEqual(len(brief["cases"]), 4)
        self.assertFalse(any(brief[k] for k in ("verified_accuracy", "verified_forward", "trading_authority",
                                                 "automatic_promotion", "grading_enabled")))
        self.assertEqual(brief["evidence_id"], self.full["evidence_id"])
        self.assertEqual(brief["accounts"]["comparison_id"], self.full["funded"]["comparison_id"])
        self.assertEqual(len(brief["accounts"]["cases"]), 4)
        self.assertEqual(brief["accounts"]["cases"][0]["completed"], 3)
        for case, original in zip(brief["accounts"]["cases"], self.full["funded"]["scenarios"], strict=True):
            self.assertEqual(case["calendar"], original["original"]["calendar"])
            self.assertNotIn("last_events", case["calendar"])
            self.assertEqual(sum(y["completed"] for y in case["calendar"]["years"]), case["completed"])
        original = brief["cases"][0]["original"]
        self.assertEqual(original["included"]["completed"], 8)
        self.assertEqual(original["included"]["unfilled"], 4)
        self.assertEqual(original["sales"]["wins"], 1)
        self.assertEqual(original["sales"]["net_win_rate_pct"], 12.5)
        self.assertEqual(original["profit"]["accuracy_pct"], 87.5)
        self.assertEqual(original["profit"]["positive_calls"], 0)
        self.assertEqual(original["profit"]["paired_advantage_pp"], 0)
        self.assertEqual(original["profit"]["missed_positives"], 1)
        self.assertIsNone(original["profit"]["precision"])
        self.assertEqual(original["direction"]["correct"], 1)
        self.assertEqual(original["direction"]["positive_calls"], 8)
        self.assertEqual(original["direction"]["false_positives"], 7)
        self.assertEqual(original["direction"]["correct_negatives"], 0)
        self.assertEqual(original["benchmark"]["matched"], 8)
        self.assertEqual(brief["cases"][0]["first_per_issuer"]["reservations"], 3)
        self.assertNotIn("details", json.dumps(brief, allow_nan=False))
        original["sales"]["wins"] = 999
        self.assertEqual(benchmark_summary(self.full)["cases"][0]["original"]["sales"]["wins"], 1)

    def test_conflicting_totals_and_grading_claims_fail_closed(self):
        from stock_pick_lab.horizon_benchmark import benchmark_summary
        for path in (("verified_accuracy",), ("swing", "pending"), ("positional", "latest", "excluded_paths"),
                     ("swing", "original", "normal", "outcome_evidence", "included", "unfilled"),
                     ("swing", "original", "normal", "all", "profit_forecast", "correct_positive_calls"),
                     ("swing", "original", "normal", "all", "benchmark", "matched")):
            changed = deepcopy(self.full)
            target = changed
            for field in path[:-1]:
                target = target[field]
            target[path[-1]] += 100
            with self.subTest(path=path), self.assertRaises(ValueError):
                benchmark_summary(changed)
        with self.assertRaisesRegex(ValueError, "summary"):
            self.case.replay("--benchmark-summary", "--cash-summary")

    def test_released_swing_extension_matches_the_full_report_and_preserves_main_accounts(self):
        from stock_pick_lab.horizon_benchmark import benchmark_summary
        report = self.case.replay("--funded-horizons", "--release-before", "2025-12-25")
        review = report["release_review"]["funded"]["window_extension"]
        brief = benchmark_summary(report)
        self.assertEqual(brief["accounts"]["cases"], benchmark_summary(self.full)["accounts"]["cases"])
        summary = brief["accounts"]["window_extension"]
        self.assertEqual(summary["status"], "compared")
        self.assertEqual((summary["swing_dates"], summary["common_dates"], summary["extra_dates"]), (6, 1, 5))
        self.assertEqual(len(summary["scenarios"]), 2)
        for row, full in zip(summary["scenarios"], review["scenarios"], strict=True):
            for method in ("original", "confirmed"):
                self.assertEqual(row[method]["net_change"], full[method]["net_change"])
                self.assertNotIn("extended", row[method])
        review["scenarios"][0]["original"]["net_change"] = "1234"
        with self.assertRaises(ValueError):
            benchmark_summary(report)

    def test_unelapsed_orders_do_not_create_a_model_score(self):
        r = self.case.replay("--benchmark-summary", day=self.case.demo["first_signal"])
        self.assertIsNone(r["accounts"])
        for case in r["cases"]:
            self.assertEqual(case["mature"], 0)
            self.assertGreater(case["pending"], 0)
            self.assertIsNone(case["original"]["direction"]["accuracy_pct"])
            self.assertIsNone(case["original"]["profit"]["brier"])
            self.assertIsNone(case["original"]["sales"]["wilson_95_pct"])

    def test_missing_bars_in_real_replay_preserve_the_time_of_failure(self):
        from stock_pick_lab.horizon_benchmark import OutcomeEvidence
        from tests.test_horizon_sale import bar, history, run_sale

        data = history()
        counts = OutcomeEvidence()
        for index in (400, 402):
            broken = deepcopy(data)
            del broken["bars"][index]
            counts.add(run_sale(broken))
        bar(data, 1, open=110, high=111)
        counts.add(run_sale(data))
        report = counts.report()
        self.assertEqual(report["before_entry_reasons"], {"missing_session": 1})
        self.assertEqual(report["after_entry_reasons"], {"missing_session": 1})
        self.assertEqual((report["unfilled"], report["missing_opening_session"]), (1, 1))

    def test_cash_scores_keep_their_own_labels_and_cutoff(self):
        args = ("--two-stage-cash", "--cash-from", self.case.demo["first_signal"],
                "--release-before", "2025-12-25")
        cash = self.case.replay(*args, "--cash-summary")
        brief = self.case.replay(*args, "--benchmark-summary")
        self.assertEqual(brief["cash"]["review_id"], cash["review_id"])
        self.assertEqual(brief["evidence_id"], cash["evidence_id"])
        self.assertEqual(brief["cases"][0]["original"]["profit"]["scored"], 8)
        self.assertEqual([row["scored"] for row in brief["cash"]["cases"]], [0] * 8)
        self.assertTrue(all(row["passed"] is None for row in brief["cash"]["cases"]))

    def test_date_controls_are_scoped_to_each_window_and_require_intact_decisions(self):
        from stock_pick_lab.date_controls import controls_id
        from stock_pick_lab.horizon_benchmark import benchmark_summary

        with self.assertRaisesRegex(ValueError, "funded-horizons"):
            self.case.replay("--date-controls")
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.case.invoke("serve", *self.case.inputs, "--as-of", self.case.demo["as_of"],
                             "--funded-horizons", "--date-controls")
        args = ("--funded-horizons", "--detail-limit", "0", "--release-before", "2025-12-25")
        report = self.case.replay(*args, "--date-controls")
        before = self.case.replay(*args)
        for name in ("swing", "positional"):
            self.assertEqual(before[name], report[name])
        for group in (report, report["release_review"]):
            study = group["funded"]
            self.assertEqual(study["date_controls_id"], controls_id(study["scenarios"]))
            for case in study["scenarios"]:
                self.assertFalse(case["date_controls"]["verified_accuracy"])
                self.assertEqual(case["date_controls"]["planned_dates"], case["planned_dates"])
        self.assertNotEqual(report["funded"]["date_controls_id"], report["release_review"]["funded"]["date_controls_id"])
        brief = benchmark_summary(report)
        self.assertEqual(brief, self.case.replay(*args, "--date-controls", "--benchmark-summary"))
        for row, case in zip(brief["accounts"]["cases"], report["funded"]["scenarios"], strict=True):
            self.assertEqual(row["date_controls"], case["date_controls"])
        for field in ("date_controls_id", "date_controls", "effects"):
            bad = deepcopy(report)
            funded = bad["funded"]
            case = funded["scenarios"][0]
            del {"date_controls_id": funded, "date_controls": case, "effects": case["date_controls"]}[field][field]
            with self.assertRaises(ValueError):
                benchmark_summary(bad)

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to test response schemas")
    def test_optional_comparisons_cannot_bypass_the_agent_schema(self):
        from stock_pick_lab.horizon_benchmark import benchmark_summary
        from stock_pick_lab.tool_results import BenchmarkAccounts, FundedStudy

        for model, data, key in ((FundedStudy, self.full["funded"], "scenarios"),
                                 (BenchmarkAccounts, benchmark_summary(self.full)["accounts"], "cases")):
            self.assertEqual(model.model_validate(data).model_dump(), data)
            for field in ("date_controls", "stop_fill_review"):
                for value in ({"verified_accuracy": True}, None):
                    with self.subTest(model=model.__name__, field=field, value=value):
                        candidate = deepcopy(data)
                        candidate[key][0][field] = value
                        with self.assertRaises(ValueError):
                            model.model_validate(candidate)

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to test the agent connection")
    def test_agent_summary_is_read_only_and_uses_the_startup_replay(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        expected = self.case.replay("--funded-horizons", "--stop-fill-review", "--date-controls", "--benchmark-summary")
        params = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "stock_pick_lab", "serve", "--horizon-replay", "--funded-horizons", "--stop-fill-review",
            "--date-controls", *self.case.inputs, "--as-of", self.case.demo["as_of"]])

        async def check():
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool = next(t for t in (await client.list_tools()).tools if t.name == "review_benchmarks")
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertFalse(tool.annotations.openWorldHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                self.assertIn("cases", tool.outputSchema["required"])
                for field in ("opening_equity", "carried_sales", "net_without_best_quarter",
                              "stop_fill_review", "zero_spread", "downstream", "date_controls", "within_dates",
                              "multiple_dates", "median_net"):
                    self.assertIn(field, json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
        asyncio.run(check())

    def test_dashboard_compares_the_same_predictions_at_both_costs(self):
        path = self.case.root / "benchmarks.html"
        brief = self.case.replay("--funded-horizons", "--benchmark-summary", "--order-dashboard", str(path))
        html = path.read_text(encoding="utf8")
        self.assertIn("How much did the forecast add?", html)
        self.assertIn("Always negative", html)
        self.assertIn("Unknown before entry", html)
        self.assertIn("Missing opening session", html)
        self.assertIn("1 of 8", html)
        self.assertNotIn("costs costs", html)
        self.assertIn("87.5", html)
        self.assertEqual(brief["cases"][0]["original"]["profit"]["missed_positives"], 1)
