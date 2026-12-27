"""Annual holdout boundaries and stop-distance experiments on fictional histories."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.picks import pick_stocks
from tests.test_evidence import fixture


class StopStudyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "fiction.evidence.json"
        self.plan = self.root / "distance.study.json"
        self.cli = parser()

    def market(self, data):
        self.path.write_text(json.dumps(data))
        return load_evidence(self.path, date.fromisoformat(data["sessions"][-1]["date"])).market()

    def test_date_weighted_probability_tie_does_not_cross_the_strict_gate(self):
        from stock_pick_lab.stop_study import _prior

        rows = [(date(2018, 1, 2) + timedelta(days=i), (), True, k < wins)
                for i, wins in enumerate([3, 6] * 64) for k in range(10)]
        self.assertEqual(_prior(rows)["profit_probability"], .45)

    def test_later_annual_fit_waits_for_whole_windows_and_cannot_change_earlier_scores(self):
        from stock_pick_lab import stop_demo
        from stock_pick_lab.stop_model import fit_pair

        # Extend the same fictional process through the second signal year.
        with patch.object(stop_demo, "_WINDOWS", 82), patch.object(stop_demo, "_HOLDOUT", date(2027, 1, 1)):
            demo = stop_demo.write_stop_demo(self.path, "us")
        args = ["--evidence", str(self.path), "--selector", demo["selector"]]
        plan = run(self.cli.parse_args(["prepare-stops", *args, "--as-of", demo["base"], "--windows", "82",
                                        "--holdout-start", demo["holdout_start"], "--output", str(self.plan)]))
        last = []

        def fit(records):
            last.append(max(row[0] for row in records))
            return fit_pair(records)

        def review():
            return run(self.cli.parse_args(["review-stops", *args, "--as-of", demo["as_of"],
                                            "--study", str(self.plan), "--study-id", plan["study_id"]]))

        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=fit):
            result = review()
        self.assertEqual([day.year for day in last], [2024, 2025])
        self.assertEqual(set(result["annual"]), {"2025", "2026"})
        self.assertEqual(sum(y["windows"] for y in result["annual"].values()), 82)
        self.assertEqual(result["coverage"]["dates"], 82)
        self.assertIsNotNone(result["comparison"]["top_3"]["sale_rise"]["with_stop_minus_control"]["paired"]["blocks"])
        self.assertEqual(result["funded"]["normal"]["with_stop_vs_control"]["common_windows"], 82)
        data = json.loads(self.path.read_bytes())
        for row in data["bars"]:
            if row["date"] == demo["as_of"] and not row["ticker"].startswith("INDEX:"):
                row["close"] = row["low"]
        self.path.write_text(json.dumps(data))
        changed = review()
        self.assertNotEqual(result["evaluation_input_id"], changed["evaluation_input_id"])
        self.assertEqual(result["forecast_id"], changed["forecast_id"])
        self.assertEqual(result["annual"]["2025"], changed["annual"]["2025"])
        self.assertEqual(result["annual"]["2026"]["training"], changed["annual"]["2026"]["training"])

    def test_unchanged_closes_produce_different_stop_distances(self):
        from stock_pick_lab.stop_study import _inputs

        data = fixture()
        market = self.market(data)
        candidate = market.candidates(204)[0]
        before = _inputs(candidate)
        self.assertEqual(len(before), 7)
        self.assertEqual(before[-1], 4)
        for bar in data["bars"]:
            if bar["ticker"] == candidate["ticker"]:
                bar["high"] = bar["close"] + 1
                bar["low"] = bar["close"] - 1
        wider = self.market(data).candidates(204)[0]
        after = _inputs(wider)
        self.assertEqual(before[:6], after[:6])
        for row in (candidate, wider):
            row["features"]["log_volatility_20_pct"] = 2
            row["features"]["volatility_adjusted_momentum"] = .25
        # On a moderate volatility scale the extra input is sensitive to the original range.
        self.assertGreater(_inputs(wider)[-1], _inputs(candidate)[-1])
        same = {**candidate, "stop": candidate["close"] * .96}
        self.assertAlmostEqual(_inputs(same)[-1], .5)
        self.assertAlmostEqual(_inputs({**same, "stop": same["close"] * .92})[-1], 1)
        self.assertTrue(all(-4 <= x <= 4 for x in after))
        self.assertIsNone(_inputs({**same, "features": {**same["features"], "log_volatility_20_pct": 1e-10}}))

    def test_agent_filters_use_uncapped_distance_and_original_dates(self):
        data = fixture()
        market = self.market(data)
        item, = pick_stocks(market)["matches"]
        current = item["current"]["stop_distance"]
        self.assertGreater(current["sigma"], 16)
        self.assertEqual(current["capped_input"], 4)
        self.assertIsNotNone(item["previous"]["stop_distance"])
        self.assertAlmostEqual(item["stop_distance_change_sigma"],
                               current["sigma"] - item["previous"]["stop_distance"]["sigma"])
        self.assertTrue(pick_stocks(market, max_stop_sigma=current["sigma"])["matched"])
        self.assertFalse(pick_stocks(market, max_stop_sigma=16)["matched"])
        for invalid in (True, -1, 0, float("inf"), float("nan"), 10**999):
            with self.assertRaises(ValueError):
                pick_stocks(market, max_stop_sigma=invalid)
        args = ["pick-stocks", "--evidence", str(self.path), "--as-of", str(market.as_of)]
        result = run(self.cli.parse_args([*args, "--max-stop-sigma", "16"]))
        self.assertEqual(result["matched"], 0)
        self.assertFalse(result["verified_accuracy"])
        data["bars"][-2]["volume"] = 0
        skipped = self.market(data)
        match, = pick_stocks(skipped, ticker=item["ticker"])["matches"]
        self.assertIsNone(match["current"]["stop_distance"])
        self.assertFalse(pick_stocks(skipped, ticker=item["ticker"], max_stop_sigma=1000)["matched"])

    def prepare(self, market, base, holdout="2026-06-01", windows=2):
        args = ["prepare-stops", "--evidence", str(self.path), "--as-of", str(market.sessions[base]),
                "--holdout-start", holdout, "--windows", str(windows), "--output", str(self.plan)]
        return run(self.cli.parse_args(args))

    def review(self, study, day):
        return run(self.cli.parse_args(["review-stops", "--evidence", str(self.path), "--as-of", str(day),
                                        "--study", str(self.plan), "--study-id", study["study_id"]]))

    def test_unsupported_training_does_not_fit_or_use_any_test_labels(self):
        market = self.market(fixture(count=280))
        base = max(i for i, d in enumerate(market.sessions) if d.year == 2025)
        study = self.prepare(market, base)
        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("trained")):
            result = self.review(study, market.sessions[-1])
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("insufficient_span", result["blocked_by"])
        self.assertIsNone(result["comparison"])
        self.assertIsNone(result["funded"])
        self.assertFalse(result["automatic_promotion"])
        self.assertFalse(result["verified_accuracy"])
        self.assertFalse(result["probability_available"])
        self.assertTrue(result["training"]["purged_dates"])
        # Last annual signal has only four subsequent sessions, so only 11 mature.
        self.assertEqual(result["training"]["support"]["completed"], 11)
        self.assertEqual(result["training"]["support"]["distinct_dates"], 11)

    def test_chronology_and_evidence_are_frozen_before_any_fit(self):
        data = fixture(count=280)
        market = self.market(data)
        base = max(i for i, d in enumerate(market.sessions) if d.year == 2025)
        for i, holdout in ((base - 1, "2026-06-01"), (base, "2026-01-04")):
            with self.assertRaises(ValueError):
                self.prepare(market, i, holdout)
        study = self.prepare(market, base, str(market.sessions[-1]))
        with self.assertRaises(FileExistsError):
            self.prepare(market, base)
        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("trained")):
            with self.assertRaises(ValueError):
                self.review(study, market.sessions[-1])
            from stock_pick_lab.stop_study import review_stops

            # Python callers can mutate a derived view. Guard the original decision.
            stale = market.reproject()
            stale.sessions = stale.sessions[:-1]
            stale.as_of = stale.sessions[-1]
            with self.assertRaisesRegex(ValueError, "holdout"):
                review_stops(stale, self.plan, study["study_id"])
            with self.assertRaises(ValueError):
                self.review({"study_id": "ff" * 32}, market.sessions[-2])
            data["bars"][0]["volume"] += 1
            self.market(data)
            with self.assertRaises(ValueError):
                self.review(study, market.sessions[-2])
        self.assertFalse(any(p.suffix == ".model" for p in self.root.iterdir()))

    def test_matched_forecasts_and_separate_accounts_on_the_installer_example(self):
        from stock_pick_lab.provenance import _MODULES
        from stock_pick_lab.release import _record

        demo = run(self.cli.parse_args(["demo", "--format", "stops", "--market", "us", "--output", str(self.path)]))
        self.assertTrue(demo["synthetic"])
        inputs = ["--evidence", str(self.path), "--selector", "full"]
        plan = run(self.cli.parse_args(["prepare-stops", *inputs, "--as-of", demo["base"], "--windows", "6",
                                         "--holdout-start", demo["holdout_start"], "--output", str(self.plan)]))
        saved = self.plan.read_bytes()
        self.assertEqual(_record(saved)[0], "stop_plan")
        self.assertTrue({"stop_study", "stop_metrics", "stop_model"} <= set(_MODULES))

        def review(day):
            return run(self.cli.parse_args(["review-stops", *inputs, "--as-of", day, "--study", str(self.plan),
                                            "--study-id", plan["study_id"]]))

        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("early fit")):
            pending = review(demo["first_signal"])
            self.assertEqual(pending["status"], "pending")
            self.assertIsNone(pending["comparison"])
        completed = review(demo["as_of"])
        self.assertEqual(completed["status"], "diagnostic_only")
        self.assertEqual(self.plan.read_bytes(), saved)
        self.assertFalse(completed["verified_accuracy"] or completed["calibration_verified"]
                         or completed["automatic_promotion"] or completed["probability_available"])
        self.assertFalse(completed["training"]["blocked_by"])
        self.assertEqual(completed["coverage"]["dates"], 6)
        self.assertGreaterEqual(completed["training"]["support"]["completed"], 300)
        primary = completed["comparison"]["top_3"]
        self.assertGreater(primary["sales"], 0)
        self.assertEqual(primary["sales"], primary["completed"] - primary["completed_without_scores"])
        self.assertEqual(primary["offered"], sum(primary[k] for k in ("completed", "unfilled", "skipped", "unresolved")))
        for metric in ("sale_rise", "profit"):
            for name in ("control", "with_stop", "prior"):
                self.assertEqual(primary[metric][name]["scored"], primary["sales"])
            self.assertIsNotNone(primary[metric]["with_stop_minus_control"]["brier"])
        for scenario in ("normal", "doubled"):
            case = completed["funded"][scenario]
            for name in ("control", "with_stop", "original"):
                account = case[name]["account"]
                self.assertEqual(account["wins"], case[name]["sales"]["wins"])
                self.assertEqual(account["completed"], case[name]["sales"]["completed"])
                self.assertAlmostEqual(account["ending_cash"] - account["initial_capital"], case[name]["sales"]["net"])
            self.assertAlmostEqual(case["with_stop_vs_control"]["full_net_difference"],
                                   case["with_stop"]["account"]["ending_cash"] - case["control"]["account"]["ending_cash"])
        json.dumps(completed, allow_nan=False)

        # A price arriving after the planned exit cannot settle the funded path.
        data = json.loads(self.path.read_bytes())
        for bar in data["bars"]:
            if bar["date"] == demo["as_of"] and not bar["ticker"].startswith("INDEX:"):
                bar["received_at"] = data["sessions"][-1]["decision"][:19] + ".000001-05:00"
        self.path.write_text(json.dumps(data))
        late = review(demo["as_of"])
        self.assertEqual(late["forecast_id"], completed["forecast_id"])
        self.assertIn("unresolved_test_sales", late["blocked_by"])
        for cost in ("normal", "doubled"):
            self.assertIn(f"incomplete_{cost}_account", late["blocked_by"])
            case = late["funded"][cost]
            self.assertIsNone(case["original"]["account"]["ending_cash"])
            self.assertIsNone(case["with_stop"]["vs_original"]["full_net_difference"])
            self.assertEqual(case["with_stop"]["vs_original"]["common_windows"], 5)
