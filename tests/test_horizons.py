"""Checks for two separately recorded sale horizons and no implicit grading."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.validation import _digest
from tests import test_forecasts


class HorizonBookTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.cli = parser()

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def demo(self, venue="us"):
        output = self.folder / venue
        demo = self.invoke("demo", "--format", "horizons", "--market", venue, "--output", str(output))
        self.path = Path(demo["book"])
        self.study = demo["study_id"]
        self.inputs = ["--book", str(self.path), "--study-id", self.study,
                       "--evidence", demo["evidence"], "--selector", "full"]
        return demo

    def test_demo_retains_unrestricted_rank_and_separate_ungraded_forecasts(self):
        demo = self.demo()
        before = {p: p.read_bytes() for p in self.path.iterdir()}
        plan = json.loads((self.path / "plan.study.json").read_bytes())
        self.assertIn("horizon_models", plan)
        self.assertEqual(plan["horizon_policy"]["capital_per_listing"], plan["settings"]["capital"])
        self.assertTrue(demo["synthetic"])
        report = self.invoke("review-forecasts", *self.inputs, "--as-of", demo["as_of"])
        self.assertEqual(report["mature_dates"], 6)
        self.assertFalse(report["verified_accuracy"])
        review = report["horizons"]
        records = [json.loads(p.read_bytes()) for p in sorted(self.path.glob("*.reservation.json"))]
        self.assertEqual(review["recorded_dates"], len(records))
        self.assertEqual(review["empty_dates"], sum(not r["shortlists"]["rank"] for r in records))
        self.assertTrue(any(r["shortlists"]["rank"] != r["shortlists"]["calls"] for r in records))
        total = 0
        for record in records:
            rows = record["horizon_forecasts"]
            self.assertEqual([row["ticker"] for row in rows], record["shortlists"]["rank"])
            self.assertEqual([row["rank"] for row in rows], list(range(1, len(rows) + 1)))
            self.assertLessEqual(len(rows), 3)
            for item in rows:
                self.assertEqual(item["swing"]["feature_id"], item["positional"]["feature_id"])
                self.assertEqual(item["swing"]["judgment"], "kept")
                self.assertEqual(item["positional"]["judgment"], "below_half")
                self.assertLess(item["positional"]["expected_gross"], 0)
            total += len(rows)
        self.assertGreater(total, 0)
        for mode, length in (("swing", 15), ("positional", 90)):
            section = review[mode]
            self.assertEqual(section["horizon_sessions"], length)
            self.assertEqual(section["reservations"], total)
            self.assertEqual(sum(section["judgments"].values()), total)
            self.assertEqual(section["graded_sales"], 0)
            self.assertIsNone(section["net_pnl"])
            self.assertIsNone(section["accuracy"])
        self.assertEqual(review["positional"]["dates_without_kept"], len(records))
        self.assertFalse(review["grading_enabled"] or review["automatic_promotion"])
        self.assertNotIn('"horizon_models":', json.dumps(report))
        self.assertEqual(before, {p: p.read_bytes() for p in self.path.iterdir()})

    def test_future_reservations_are_not_visible_and_missed_dates_are_not_empty_lists(self):
        demo = self.demo()
        first, second, *_ = sorted(self.path.glob("*.reservation.json"))
        day = first.name.split(".")[0]
        second.write_bytes(b"bad")
        result = self.invoke("review-forecasts", *self.inputs, "--as-of", day)
        self.assertEqual(result["horizons"]["recorded_dates"], 1)
        self.assertEqual(result["pending_dates"], 1)
        second.unlink()
        (self.path / second.name.replace("reservation", "receipt")).unlink()
        result = self.invoke("review-forecasts", *self.inputs, "--as-of", demo["as_of"])
        self.assertEqual(result["horizons"]["recorded_dates"], 5)
        self.assertEqual(result["horizons"]["missing_dates"], result["missed_dates"])
        self.assertEqual(len(result["missed_dates"]), 1)
        self.assertEqual(result["horizons"]["positional"]["dates_without_kept"], 5)

    def test_recomputed_receipt_cannot_hide_an_altered_estimate_or_rank(self):
        demo = self.demo()
        path = next(p for p in self.path.glob("*.reservation.json")
                    if len(json.loads(p.read_bytes())["horizon_forecasts"]) > 1)
        receipt = self.path / path.name.replace("reservation", "receipt")
        raw = path.read_bytes()
        for field in ("profit_probability", "feature_id", "issuer", "order", "missing"):
            with self.subTest(field=field):
                record = json.loads(raw)
                rows = record["horizon_forecasts"]
                if field == "order":
                    rows.reverse()
                elif field == "missing":
                    rows.pop()
                elif field == "issuer":
                    rows[0][field] = "different"
                else:
                    rows[0]["positional"][field] = "de" * 32 if field == "feature_id" else .033
                path.write_text(json.dumps(record))
                marker = json.loads(receipt.read_bytes())
                del marker["receipt_sha256"]
                marker["forecast_sha256"] = _digest(record)
                marker["receipt_sha256"] = _digest(marker)
                receipt.write_text(json.dumps(marker))
                with self.assertRaises(ValueError):
                    self.invoke("review-forecasts", *self.inputs, "--as-of", demo["as_of"])

    def test_empty_and_below_half_reservations_are_verified_and_idempotent(self):
        from stock_pick_lab.horizons import fictional_models

        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        through = case.base.as_of
        models = fictional_models(through)
        model_path = self.folder / "models.json"
        model_path.write_text(json.dumps(models))
        book = self.folder / "history"
        plan = forecasts.prepare_forecasts(case.base, book, 2, case.model_id, through, .4,
                                           horizon_models=model_path)
        self.assertNotIn("horizon_models", plan["plan"])
        self.assertEqual(plan["plan"]["horizon_policy"]["models_id"], _digest(models))
        model_path.write_text("{}")  # The file from setup is never reopened.
        study = plan["study_id"]
        for i, probability in ((253, None), (258, .2)):
            mark = case.view(i)
            stamp = mark.evidence.cutoff + timedelta(seconds=1)
            snapshot, scores = case.inputs(i, probability)
            with patch("stock_pick_lab.forecasts._now", return_value=stamp):
                check = forecasts.forecast_status(mark, book, study, snapshot=snapshot, forecasts=scores)
                self.assertTrue(check["preflight"]["ready"])
                self.assertEqual(check["preflight"]["horizon_listings"], int(i == 258))
                saved = forecasts.reserve_forecast(mark, book, study, snapshot, scores)
                self.assertEqual(saved["horizon_listings"], int(i == 258))
                self.assertTrue(forecasts.reserve_forecast(mark, book, study, snapshot, scores)["reused"])
        summary = forecasts.review_forecasts(case.market, book, study)["horizons"]
        self.assertEqual(summary["empty_dates"], 1)
        self.assertEqual(summary["swing"]["reservations"], 1)
        self.assertEqual(summary["swing"]["dates_without_kept"], 1)
        self.assertEqual(summary["positional"]["dates_without_kept"], 2)
        self.assertEqual(summary["swing"]["graded_sales"], 0)

    def test_grade_filters_compare_the_same_issuer_with_no_change_to_the_vote(self):
        demo = self.demo()
        as_of = "2025-12-24"
        market = load_evidence(Path(demo["evidence"]), date.fromisoformat(as_of)).market(selector="full")
        history = load_forecast_history(market, self.path, self.study)
        base = pick_stocks(market, history=history)
        swing = self.invoke("pick-stocks", *self.inputs, "--as-of", as_of,
                            "--horizon", "swing", "--horizon-filter", "kept")
        self.assertGreater(swing["matched"], 0)
        ranks = []
        changes = []
        for item in swing["matches"]:
            current = item["current"]["forecast"]
            self.assertEqual(current["horizons"]["swing"]["judgment"], "kept")
            self.assertEqual(current["horizons"]["positional"]["judgment"], "below_half")
            ranks.append(current["model_rank"])
            prior = pick_stocks(market, history=history, ticker=item["ticker"])["matches"][0]
            self.assertEqual(item["current"]["signals"], prior["current"]["signals"])
            self.assertEqual(item["current"]["levels"], prior["current"]["levels"])
            self.assertEqual(item["track_record"], prior["track_record"])
            if item["horizon_changes"]:
                changes.append(item["horizon_changes"]["swing"])
        self.assertTrue(changes)
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(base["direction_counts"], swing["direction_counts"])
        self.assertEqual(pick_stocks(market, history=history, horizon="positional", horizon_filter="kept")["matched"], 0)
        with self.assertRaises(ValueError):
            pick_stocks(market, horizon="swing")
        with self.assertRaises(ValueError):
            pick_stocks(market, history=history, horizon_filter="kept")
        returned = history.at(market, len(market.sessions) - 1)
        key = swing["matches"][0]["ticker"]
        returned[key]["horizons"]["swing"]["judgment"] = "altered"
        self.assertEqual(history.at(market, len(market.sessions) - 1)[key]["horizons"]["swing"]["judgment"], "kept")

    def test_wider_rank_is_never_backfilled_when_a_horizon_abstains(self):
        from stock_pick_lab.horizons import fictional_models, freeze_horizons

        models = fictional_models(date(2024, 12, 31))
        demo = self.demo()
        rec = max((json.loads(p.read_bytes()) for p in self.path.glob("*.reservation.json")),
                  key=lambda r: len(r["shortlists"]["rank"]))
        template = next(r for r in rec["snapshot"]["candidates"] if r["status"] == "WATCH")
        pool = [dict(template, ticker=f"XNAS:S{i}", issuer=f"enterprise-{i}") for i in range(4)]
        pool[0]["features"] = {**template["features"], "volatility_adjusted_momentum": None}
        rows = freeze_horizons(models, pool, ["XNAS:S0", "XNAS:S2", "XNAS:S1"])
        self.assertEqual(rows[0]["swing"]["judgment"], "abstained")
        self.assertEqual([r["ticker"] for r in rows], ["XNAS:S0", "XNAS:S2", "XNAS:S1"])
        self.assertTrue(demo["synthetic"])

    def test_elapsed_long_windows_have_no_grade_or_cross_year_refit(self):
        from stock_pick_lab.horizons import HorizonAudit, configure, fictional_models

        through = date(2024, 12, 30)
        policy = configure(fictional_models(through), through, 85000, "GBP")["horizon_policy"]
        audit = HorizonAudit(policy)
        rows = [{"swing": {"judgment": "kept"}, "positional": {"judgment": "below_prior"}}]
        for elapsed in (14, 15, 89, 90):
            audit.include(rows, elapsed)
        result = audit.report([], [])
        self.assertEqual(result["swing"]["elapsed_windows"], 3)
        self.assertEqual(result["positional"]["elapsed_windows"], 1)
        for key in ("swing", "positional"):
            self.assertEqual(result["policy"]["profiles"][key]["released_on"], str(through))
            self.assertEqual(result[key]["graded_sales"], 0)
            self.assertIsNone(result[key]["accuracy"])
            self.assertIsNone(result[key]["net_pnl"])

    def test_unrepresentable_percentage_change_never_becomes_infinite_json(self):
        from stock_pick_lab.picks import _horizon_changes

        def signal(value):
            return {"forecast": {"horizons": {"swing": {"expected_gross": value, "profit_probability": .4,
                    "sale_rise_probability": .6, "judgment": "kept"}}}}
        result = _horizon_changes(signal(1e308), signal(.05))
        self.assertIsNone(result["swing"]["gross_change_pp"])
        self.assertEqual(result["swing"]["gross_change_reason"], "outside_numeric_range")
        json.dumps(result, allow_nan=False)
