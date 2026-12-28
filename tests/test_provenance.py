"""Verify replay compatibility against self-contained fictional records."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import __version__, provenance
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import (
    prepare_forecasts,
    reserve_forecast,
    review_forecasts,
)
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import _record, capture, evaluate
from stock_pick_lab.study import prepare_study, review_study
from tests.test_evidence import fixture


class ImplementationTests(unittest.TestCase):
    def test_normalize_line_endings_only_and_cover_replay_dependencies(self):
        names = set()

        def source(name):
            names.add(name)
            return b"first\nsecond\n"

        baseline = provenance._source_hash(source)
        self.assertEqual(baseline, provenance._source_hash(lambda _: b"first\r\nsecond\r\n"))
        expected = {"provenance", "snapshot", "archive", "study", "forecasts", "shortlist",
                    "paired_orders", "paired_replay",
                    "arithmetic", "charges", "coverage", "data", "direction", "economics", "evidence",
                    "funding", "history", "profit_metrics", "profit_reference", "ranking", "replay",
                    "research", "validation", "rsi_metrics", "rsi_momentum", "intraday", "minute_account",
                    "minute_panel", "minute_replay", "feedback_picks", "feedback_review", "funded_matches",
                    "positive_feedback", "positive_metrics", "sale_chain", "quantity_accounts", "quantity_fits",
                    "quantity_metrics", "quantity_overlap", "quantity_picks", "quantity_review",
                    "opening_audit", "opening_review", "sale_integrity", "forecast_windows", "forecast_codec",
                    "deviation_fit", "deviation_metrics", "forecast_deviation", "quotes", "portfolio_risk",
                    "reaction_concentration", "spacing_metrics", "training_spacing",
                    "gross_correction", "gross_metrics", "order_review", "stop_budget", "account_dependence",
                    "omission_metrics", "scenario_overlap", "stop_return_metrics",
                    "market_attribution", "market_conditions", "market_filter", "market_review",
                    "correlation", "disclosure_sources", "updates",
                    "breadth_input", "breadth_fit", "breadth_study", "spaced_alternative",
                    "market_coverage", "outcome_links", "exit_history", "trade_bars", "proposal_volume", "purchase_checks",
                    "screen_forecasts", "slot_screen", "slot_metrics", "slot_review", "slot_marks", "slot_costs", "slot_stress",
                    "entry_history", "entry_review", "quote_disputes",
                    "lot_sensitivity", "policy_payoffs",
                    "action_audit", "action_scenario",
                    "calendar_worksheet", "renames", "rename_history", "rename_metrics"}
        self.assertTrue(expected <= names)
        for changed in names.copy():
            with self.subTest(module=changed):
                self.assertNotEqual(baseline, provenance._source_hash(
                    lambda name, target=changed: b"other\n" if name == target else source(name)))

    def test_installed_module_bytes_reconstruct_the_same_pin_with_crlf(self):
        def crlf(name):
            return provenance._read_source(name).replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")

        self.assertEqual(provenance._source_hash(crlf), provenance.implementation_pin()["sha256"])

    def test_installed_pin_is_stable_and_never_uses_a_caller_supplied_file(self):
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file read")):
            pin = provenance.implementation_pin()
            self.assertEqual(pin["release"], __version__)
            self.assertRegex(pin["sha256"], r"^[0-9a-f]{64}$")
            provenance.require_implementation({"implementation": pin})
            pin["sha256"] = "other"
            self.assertNotEqual(pin, provenance.implementation_pin())
            for bad in (None, "old", pin, dict(provenance.implementation_pin(), path="local.py")):
                with self.assertRaisesRegex(provenance.ReplayVersionError, "original release"):
                    provenance.require_implementation({"implementation": bad})


class ReplayPinTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        source = self.root / "market.json"
        data = fixture(count=206)
        source.write_text(json.dumps(data), encoding="utf8")
        self.day = date.fromisoformat(data["sessions"][-1]["date"])
        self.market = load_evidence(source, self.day).market()
        self.base = self.market.at(199).market()
        self.signal = self.market.at(200).market()
        self.record = self.root / "screen.json"

    def test_economic_files_share_a_pin_and_reject_old_code_before_grading(self):
        saved = capture(self.signal, self.record, economic=True)
        plan = prepare_study(self.base, self.root / "plan.json", 1)
        book = self.root / "forecasts"
        forecast = prepare_forecasts(self.base, book, 1, "aa" * 32, self.base.as_of, .5)
        expected = provenance.implementation_pin()
        self.assertEqual(saved["implementation"], expected)
        self.assertEqual(saved["choices"]["implementation"], expected)
        self.assertEqual(plan["plan"]["implementation"], expected)
        self.assertEqual(forecast["plan"]["implementation"], expected)
        original = self.record.read_bytes()
        with (patch.object(provenance, "_SOURCE_ID", "0" * 64),
              patch("stock_pick_lab.snapshot.evaluate_choices", side_effect=AssertionError("graded")),
              patch("stock_pick_lab.shortlist.audit_shortlists", side_effect=AssertionError("graded"))):
            with self.assertRaisesRegex(ValueError, "original release"):
                evaluate(self.market, self.record)
            with self.assertRaisesRegex(ValueError, "original release"):
                review_forecasts(self.market, book, forecast["study_id"])
        self.assertEqual(self.record.read_bytes(), original)
        self.assertEqual(evaluate(self.market, self.record)["status"], "evaluated")

    def test_missing_or_inconsistent_pin_is_never_repaired(self):
        capture(self.signal, self.record, economic=True)
        original = self.record.read_bytes()
        for field in ("snapshot", "choices"):
            data = json.loads(original)
            if field == "snapshot":
                del data["implementation"]
            else:
                data["choices"]["implementation"]["release"] = "changed"
            self.record.write_text(json.dumps(data), encoding="utf8")
            before = self.record.read_bytes()
            with (self.subTest(field=field), self.assertRaisesRegex(ValueError, "original release"),
                  patch.object(self.market, "candidates", side_effect=AssertionError("replayed"))):
                evaluate(self.market, self.record)
            self.assertEqual(self.record.read_bytes(), before)

    def test_old_study_plan_stops_before_archive_or_witness_review(self):
        path = self.root / "study.json"
        saved = prepare_study(self.base, path, 1)
        old = dict(saved["plan"])
        del old["implementation"]
        path.write_text(json.dumps(old), encoding="utf8")
        original = path.read_bytes()
        with (self.assertRaisesRegex(provenance.ReplayVersionError, "original release"),
              patch("stock_pick_lab.study._review_archive", side_effect=AssertionError("graded")),
              patch("stock_pick_lab.study._check_receipts", side_effect=AssertionError("verified"))):
            review_study(self.market, path, self.root / "unused.json", [self.record],
                         saved["study_id"], "aa" * 32)
        self.assertEqual(path.read_bytes(), original)

    def test_forecast_rejects_changed_snapshot_on_capture_and_replay(self):
        book = self.root / "forecasts"
        study = prepare_forecasts(self.base, book, 1, "aa" * 32, self.base.as_of, .5)
        stamp = self.signal.evidence.cutoff
        record = _record(self.signal, self.signal.as_of, stamp.isoformat(), 3, 5, None, economic=True)
        request = {"format": 1, "model_id": "aa" * 32, "date": record["cutoff"],
                   "record_sha256": record["record_sha256"],
                   "forecasts": [{"ticker": r["ticker"], "issuer": r["issuer"], "probability": None}
                                 for r in record["candidates"]]}
        inputs = self.root / "scores.json"
        inputs.write_text(json.dumps(request), encoding="utf8")
        self.record.write_text(json.dumps(dict(record, implementation=None)), encoding="utf8")
        args = self.signal, book, study["study_id"], self.record, inputs
        with patch("stock_pick_lab.forecasts._now", return_value=stamp):
            with self.assertRaisesRegex(ValueError, "original release"):
                reserve_forecast(*args)
            self.assertEqual(len(list(book.iterdir())), 1)
            self.record.write_text(json.dumps(record), encoding="utf8")
            reserve_forecast(*args)
        saved = next(book.glob("*.reservation.json"))
        altered = json.loads(saved.read_bytes())
        del altered["snapshot"]["implementation"]
        saved.write_text(json.dumps(altered), encoding="utf8")
        with (self.assertRaisesRegex(ValueError, "original release"),
              patch("stock_pick_lab.shortlist.audit_shortlists", side_effect=AssertionError("graded"))):
            review_forecasts(self.market, book, study["study_id"])

    def test_csv_target_records_keep_their_original_contract(self):
        bars = self.market.evidence.raw_bars
        with patch.object(provenance, "_SOURCE_ID", None):
            before = Market(bars, self.signal.as_of, self.market.benchmark)
            saved = capture(before, self.record)
            self.assertEqual(saved["format"], 1)
            self.assertNotIn("implementation", saved)
            later = Market(bars, self.day, self.market.benchmark)
            self.assertEqual(evaluate(later, self.record)["status"], "evaluated")
            path = self.root / "economic.json"
            with self.assertRaisesRegex(ValueError, "original release"):
                capture(self.signal, path, economic=True)
            self.assertFalse(path.exists())
