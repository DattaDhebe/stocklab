"""A single saved economic screen must use its own selection date and denominator."""

import json
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.archive import review_archive
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import capture, evaluate
from tests.test_evidence import fixture


def population(count):
    data = fixture()
    listing, = data["listings"]
    bars = [bar for bar in data["bars"] if bar["ticker"] == listing["ticker"]]
    for i in range(1, count):
        identity = {"ticker": f"XNAS:F{i}", "issuer": f"F{i}"}
        data["listings"].append({**listing, **identity})
        data["bars"].extend({**row, **identity} for row in bars)
    return data


class SnapshotDiagnosticTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def save(self, data, limit=1):
        day = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), day, None).market()
        path = self.root / f"{limit}.snapshot.json"
        capture(market.at(199).market(), path, limit=limit, economic=True)
        return market, path

    def test_cached_prices_cannot_change_a_dated_replay_with_the_same_identifier(self):
        market, path = self.save(fixture())
        original = evaluate(market, path)
        for ticker in (market.benchmark, "XNAS:007.A"):
            trade = market.series[ticker][market.as_of]
            market.series[ticker][market.as_of] = replace(trade, close=trade.close - .22)
            with self.subTest(ticker=ticker):
                self.assertEqual(evaluate(market, path), original)
            self.assertNotEqual(market.series[ticker][market.as_of], trade)
            market.series[ticker][market.as_of] = trade

    def test_csv_revisions_after_signal_get_a_new_valuation_identifier_in_both_reviews(self):
        source, _ = self.save(fixture())
        bars = source.evidence.raw_bars
        original = Market(bars, source.sessions[199], source.benchmark)
        original.buy_tax_bps, original.sell_tax_bps = 4, 9
        path = self.root / "csv.snapshot.json"
        capture(original, path, economic=True)
        later = Market(bars, source.as_of, source.benchmark)
        later.buy_tax_bps, later.sell_tax_bps = 4, 9
        previous_id = later.context()["input_id"]
        series = later.series[later.benchmark]
        series[later.as_of] = replace(series[later.as_of], close=series[later.as_of].close - .2)
        revised_id = later.input_digest(later.as_of)
        self.assertNotEqual(previous_id, revised_id)
        audit = evaluate(later, path)
        self.assertEqual(audit["context"]["input_id"], revised_id)
        self.assertEqual(audit["normal"]["buy_tax_bps"], 4)
        self.assertEqual(audit["doubled"]["sell_tax_bps"], 18)
        self.assertEqual(review_archive(later, [path])["context"]["input_id"], revised_id)

    def test_delayed_neighbor_still_flags_the_original_screen_after_an_observed_win(self):
        data = population(2)
        data["bars"][-6]["received_at"] = data["sessions"][200]["decision"]
        market, path = self.save(data)
        self.assertEqual(len([r for r in market.candidates(204) if r["status"] == "WATCH"]), 2)
        result = evaluate(market, path)
        self.assertEqual(result["status"], "evaluated")
        self.assertEqual(result["summary"]["hit_rate_pct"], 100)
        self.assertEqual(result["diagnostic_status"], "incomplete")
        self.assertIn("incomplete_decision_coverage", result["diagnostic_blockers"])
        self.assertFalse(result["verified_accuracy"] or result["verified_forward"])
        gap, = result["decision_coverage"]["gaps"]
        self.assertEqual(gap["date"], result["cutoff"])
        self.assertEqual((gap["affected_listings"], gap["selected"]), (1, 1))
        self.assertIn("missing_session", gap["reasons"])
        for scenario, wins in (("normal", 1), ("doubled", 0)):
            picks = result[scenario]["picks"]
            self.assertEqual((picks["completed"], picks["wins"]), (1, wins))
            self.assertIsNotNone(picks["wilson_95_pct"])
            self.assertEqual(result[scenario]["eligible_pool"]["signals"], 1)
            self.assertEqual(result[scenario]["vs_benchmark"]["matched_windows"], 1)
            self.assertIsNone(result[scenario]["vs_benchmark"]["paired"]["blocks"])
        self.assertTrue(result["warnings"])

    def test_pending_until_fifth_decision_despite_complete_price_receipts(self):
        data = fixture()
        market, path = self.save(data)
        early = market.evidence.cutoff - timedelta(microseconds=1)
        view = Evidence(_Manifest(data), market.as_of, early).market()
        with patch("stock_pick_lab.archive._Comparison.score", side_effect=AssertionError("premature grade")):
            report = evaluate(view, path)
        self.assertEqual(report["status"], "pending")
        self.assertEqual(report["diagnostic_status"], "pending")
        self.assertIn("pending_horizon", report["diagnostic_blockers"])
        self.assertFalse(report["verified_accuracy"] or report["verified_forward"])
        self.assertEqual(report["sessions_needed"], 1)
        self.assertEqual(report["outcomes"], [])
        self.assertNotIn("summary", report)
        self.assertEqual(report["decision_coverage"]["dates_without_detected_gaps"], 1)
        for name in ("normal", "doubled"):
            self.assertIsNone(report[name])
            self.assertEqual(report["benchmark_coverage"][name], "pending")
        self.assertEqual(evaluate(market, path)["diagnostic_status"], "diagnostic_only")

    def test_limits_and_both_cost_assumptions_match_a_single_archive_date(self):
        data = population(5)
        data.update(buy_tax_bps=2.5, sell_tax_bps=8)
        for limit in (1, 2, 4, 50):
            market, path = self.save(data, limit)
            original = path.read_bytes()
            report = evaluate(market, path)
            archive = review_archive(market, [path])
            self.assertEqual(report["diagnostic_status"], "diagnostic_only")
            self.assertEqual(report["diagnostic_blockers"], [])
            self.assertEqual(report["benchmark_coverage"]["ticker"], market.benchmark)
            for name in ("normal", "doubled"):
                self.assertEqual(report[name], archive[name])
                self.assertEqual(report[name]["eligible_pool"]["signals"], 5)
                self.assertEqual(report[name]["picks"]["signals"], min(limit, 5))
                self.assertEqual(report["benchmark_coverage"][name], "available")
            self.assertEqual(report["decision_coverage"], archive["decision_coverage"])
            self.assertEqual(path.read_bytes(), original)
            json.dumps(report, allow_nan=False)

    def test_unavailable_calendar_or_control_does_not_supply_a_matched_return(self):
        data = fixture()
        sessions = data["sessions"]
        sessions[202].update(calendar_known_at=sessions[202]["close"],
                             calendar_expires_at=sessions[204]["decision"])
        report = evaluate(*self.save(data))
        self.assertEqual(report["diagnostic_status"], "incomplete")
        for name in ("normal", "doubled"):
            self.assertIn(name + "_incomplete_benchmark", report["diagnostic_blockers"])
            self.assertIn(name + "_incomplete_outcomes", report["diagnostic_blockers"])
            self.assertEqual(report["benchmark_coverage"][name], "unavailable")
            self.assertIsNone(report[name]["vs_benchmark"]["mean_excess_pp"])
            self.assertIsNone(report[name]["picks"]["hit_rate_pct"])
            self.assertEqual(report[name]["picks"]["unresolved"], 1)

    def test_late_unselected_exit_does_not_erase_known_benchmark_or_picks(self):
        data = population(2)
        data["bars"][-1]["received_at"] = (
            datetime.fromisoformat(data["sessions"][-1]["decision"]) + timedelta(microseconds=1)
        ).isoformat()
        report = evaluate(*self.save(data))
        self.assertIn("normal_incomplete_controls", report["diagnostic_blockers"])
        self.assertNotIn("normal_incomplete_outcomes", report["diagnostic_blockers"])
        self.assertIsNone(report["normal"]["vs_eligible_pool"]["mean_excess_pp"])
        self.assertEqual(report["normal"]["vs_benchmark"]["matched_windows"], 1)
        self.assertEqual(report["normal"]["picks"]["completed"], 1)

    def test_partial_picks_do_not_turn_a_known_benchmark_into_a_matched_window(self):
        data = population(2)
        del data["bars"][-1]
        report = evaluate(*self.save(data, limit=2))
        self.assertEqual(report["diagnostic_status"], "incomplete")
        self.assertIsNone(report["summary"]["total_return_pct"])
        for name in ("normal", "doubled"):
            outcomes = report[name]["picks"]
            self.assertEqual((outcomes["completed"], outcomes["unresolved"]), (1, 1))
            self.assertEqual(report["benchmark_coverage"][name], "available")
            self.assertEqual(report[name]["vs_benchmark"]["matched_windows"], 0)
            self.assertIsNone(report[name]["vs_benchmark"]["mean_excess_pp"])
            self.assertIsNone(report[name]["vs_eligible_pool"]["mean_excess_pp"])

    def test_benchmark_absence_and_unknown_costs_never_default_to_free_execution(self):
        data = fixture()
        del data["cost_bps"]
        del data["benchmark"]
        data["bars"] = data["bars"][::2]
        report = evaluate(*self.save(data))
        self.assertEqual(report["diagnostic_status"], "incomplete")
        self.assertIn("benchmark_not_configured", report["diagnostic_blockers"])
        self.assertIn("missing_cost_assumptions", report["diagnostic_blockers"])
        for name in ("normal", "doubled"):
            self.assertIsNone(report[name]["vs_benchmark"])
            self.assertEqual(report["benchmark_coverage"][name], "not_configured")
            self.assertIn(name + "_no_completed_fills", report["diagnostic_blockers"])
            self.assertIsNone(report[name]["picks"]["hit_rate_pct"])

    def test_csv_target_policy_keeps_original_result_and_does_not_claim_verification(self):
        data = fixture()
        last = date.fromisoformat(data["sessions"][-1]["date"])
        bars = Evidence(_Manifest(data), last, None).raw_bars
        signal = date.fromisoformat(data["sessions"][199]["date"])
        path = self.root / "target.snapshot.json"
        capture(Market(bars, signal), path)
        pending = evaluate(Market(bars, signal), path)
        self.assertEqual(pending["diagnostic_status"], "pending")
        self.assertEqual(pending["diagnostic_blockers"], ["pending_horizon"])
        self.assertFalse(pending["verified_accuracy"] or pending["verified_forward"])
        result = evaluate(Market(bars, last), path)
        self.assertFalse(result["verified_accuracy"] or result["verified_forward"])
        self.assertEqual(result["diagnostic_status"], "diagnostic_only")
        self.assertEqual(result["diagnostic_blockers"], [])
        self.assertIn("watch_pool", result)
        self.assertNotIn("normal", result)
