"""Fictional decision clocks and private study books for forecast custody checks."""

import hashlib
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import (
    prepare_forecasts,
    reserve_forecast,
    review_forecasts,
)
from stock_pick_lab.snapshot import _record
from tests.test_evidence import fixture

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None


class ForecastTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.evidence = self.root / "evidence.json"
        self.model_id = hashlib.sha256(b"fictional model v3").hexdigest()
        self.prepare()

    def prepare(self, *venue, cadence=5):
        self.data = fixture(*venue, count=264)
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        self.days = [date.fromisoformat(s["date"]) for s in self.data["sessions"]]
        self.market = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        self.base = self.view(252)
        self.book = self.root / ("pilot-" + (venue[0] if venue else "base"))
        r = prepare_forecasts(self.base, self.book, 2, self.model_id, self.days[249], .46, cadence=cadence)
        self.study_id = r["study_id"]
        self.assertFalse(r["registered"])
        self.assertEqual(r["plan"]["primary"], "calls")

    def view(self, i):
        return self.market.at(i).market(selector="full")

    def inputs(self, i, probability=.75):
        market = self.view(i)
        stamp = market.evidence.cutoff
        original = _record(market, self.days[i], stamp.isoformat(), 3, 5, None, economic=True)
        snapshot = self.root / f"{i}.snapshot.json"
        snapshot.write_text(json.dumps(original), encoding="utf8")
        rows = [{"ticker": row["ticker"], "issuer": row["issuer"],
                 "probability": probability if row["status"] == "WATCH" else None}
                for row in original["candidates"]]
        request = {"format": 1, "model_id": self.model_id, "date": self.days[i].isoformat(),
                   "record_sha256": original["record_sha256"], "forecasts": rows}
        path = self.root / f"{i}.forecasts.json"
        path.write_text(json.dumps(request), encoding="utf8")
        return snapshot, path

    def reserve(self, i, probability=.75):
        files = self.inputs(i, probability)
        with patch("stock_pick_lab.forecasts._now", return_value=self.market.at(i).cutoff + timedelta(seconds=2)):
            return reserve_forecast(self.view(i), self.book, self.study_id, *files)

    def review(self, index=263, **kwargs):
        return review_forecasts(self.view(index), self.book, self.study_id, **kwargs)

    def test_exact_retry_reuses_the_completed_reservation_across_markets(self):
        for venue in [("NSE", "Asia/Kolkata", "INR"), ("XLON", "Europe/London", "GBP"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("XNAS", "America/New_York", "USD")]:
            self.prepare(*venue)
            first = self.reserve(253)
            self.assertFalse(first["reused"])
            before = {p: p.read_bytes() for p in self.book.iterdir()}
            retry = reserve_forecast(self.view(253), self.book, self.study_id, *self.inputs(253))
            self.assertTrue(retry["reused"])
            self.assertEqual(first["reservation_id"], retry["reservation_id"])
            with self.assertRaises(ValueError):
                self.reserve(253, .15)
            self.assertEqual({p: p.read_bytes() for p in self.book.iterdir()}, before)
            self.reserve(258, None)
            report = self.review()
            self.assertFalse(report["verified_accuracy"])
            self.assertFalse(report["verified_forward"])
            self.assertEqual(report["recorded_dates"], 2)
            self.assertEqual(report["mature_dates"], 2)
            self.assertEqual(report["missed_dates"], [])
            self.assertIsNotNone(report["disjoint"]["economics"])
            self.assertFalse(report["witnessed"])

    def test_deleting_receipt_or_adding_foreign_files_blocks_review(self):
        self.reserve(253)
        done, = self.book.glob("*.receipt.json")
        saved = done.read_bytes()
        done.unlink()
        with self.assertRaisesRegex(ValueError, "ncomplete"):
            self.review()
        with self.assertRaises(ValueError):
            self.reserve(253)
        done.write_bytes(saved)
        (self.book / "extra.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.review()

    def test_maturity_digest_advances_even_for_a_missed_slot(self):
        self.assertEqual(self.review(252)["elapsed_dates"], 0)
        before = self.review(257)
        after = self.review(258)
        self.assertNotEqual(before["evidence_id"], after["evidence_id"])
        self.assertEqual(before["mature_dates"], 0)
        self.assertEqual(after["mature_dates"], 1)
        self.assertEqual(after["missed_dates"], [self.days[253].isoformat(), self.days[258].isoformat()])
        self.assertIsNone(after["disjoint"]["economics"])
        self.reserve(258)
        self.assertIsNone(self.review()["disjoint"]["economics"])
        self.assertEqual(self.review(), self.review())

    def test_daily_calendar_keeps_overlapping_misses_in_the_right_schedule(self):
        self.prepare("XNAS", "America/New_York", "USD", cadence=1)
        self.reserve(253)
        report = self.review()
        self.assertEqual(report["elapsed_dates"], 2)
        self.assertEqual(report["missed_dates"], [self.days[254].isoformat()])
        self.assertIsNone(report["all"]["economics"])
        self.assertIsNotNone(report["disjoint"]["economics"])

    def test_no_backdating_and_late_write_is_not_complete(self):
        files = self.inputs(253)
        t = self.market.at(253).cutoff
        for clock in (t - timedelta(seconds=1), t + timedelta(seconds=301)):
            with patch("stock_pick_lab.forecasts._now", return_value=clock), self.assertRaises(ValueError):
                reserve_forecast(self.view(253), self.book, self.study_id, *files)
        body = self.book / f"{self.days[253]}.reservation.json"
        clock = patch("stock_pick_lab.forecasts._now",
                      side_effect=lambda: t + timedelta(seconds=301) if body.exists() and body.stat().st_size else t)
        with clock, self.assertRaises(ValueError):
            reserve_forecast(self.view(253), self.book, self.study_id, *files)
        self.assertEqual(len(list(self.book.glob("*.reservation.json"))), 1)
        self.assertFalse(list(self.book.glob("*.receipt.json")))
        with self.assertRaises(ValueError):
            self.review()

    def test_no_unscored_omissions_relabeling_or_replaced_source(self):
        stamp = self.market.at(253).cutoff
        for amendment in ("empty", "duplicate", "issuer", "model", "bad_score", "unknown", "record"):
            with self.subTest(case=amendment):
                snapshot, path = self.inputs(253)
                raw = json.loads(path.read_bytes())
                row = raw["forecasts"][0]
                if amendment == "empty":
                    raw["forecasts"].clear()
                elif amendment == "duplicate":
                    raw["forecasts"].append(row)
                elif amendment == "issuer":
                    row["issuer"] = "OTHER"
                elif amendment == "model":
                    raw["model_id"] = "0" * 64
                elif amendment == "bad_score":
                    row["probability"] = True
                elif amendment == "unknown":
                    raw["target"] = 1
                else:
                    raw["record_sha256"] = "1" * 64
                path.write_text(json.dumps(raw))
                with patch("stock_pick_lab.forecasts._now", return_value=stamp), self.assertRaises(ValueError):
                    reserve_forecast(self.view(253), self.book, self.study_id, snapshot, path)
        self.reserve(253)
        file, = self.book.glob("*.reservation.json")
        obj = json.loads(file.read_bytes())
        obj["shortlists"]["calls"].clear()
        file.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):
            self.review()

    def test_failed_completion_flush_cannot_be_reused_or_graded(self):
        failure = patch("stock_pick_lab.forecasts.os.fsync", side_effect=[None, OSError("storage failure")])
        with failure, self.assertRaises(OSError):
            self.reserve(253)
        with self.assertRaises(ValueError):
            self.review()
        with self.assertRaises(ValueError):
            self.reserve(253)

    def test_late_marker_publication_invalidates_the_record(self):
        t = self.market.at(253).cutoff
        files = self.inputs(253)
        marker = self.book / f"{self.days[253]}.receipt.json"
        clock = patch("stock_pick_lab.forecasts._now",
                      side_effect=lambda: t + timedelta(seconds=301) if marker.exists() and marker.stat().st_size else t)
        with (clock, patch("stock_pick_lab.forecasts._confirm_writes", side_effect=AssertionError),
              self.assertRaisesRegex(ValueError, "pending marker")):
            reserve_forecast(self.view(253), self.book, self.study_id, *files)
        with self.assertRaises(ValueError):
            self.review()

    @unittest.skipUnless(Ed25519PrivateKey, "Install the witness extra")
    def test_witness_covers_final_marker_not_only_the_snapshot(self):
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw().hex()
        path = self.root / "witness.json"

        def sign(when, record=None):
            clock = when.isoformat()
            body = "registration"
            fields = {}
            if record:
                body = f"capture/{record['date']}/{record['reservation_id']}"
                fields.update(date=record["date"], record_sha256=record["reservation_id"])
            message = f"stock-pick-lab/study-v1/{self.study_id}/{body}/{clock}".encode("ascii")
            return dict(fields, seen_utc=clock, signature=key.sign(message).hex())

        path.write_text(json.dumps({"format": 1, "study_id": self.study_id,
                                    "registration": sign(self.base.evidence.cutoff), "captures": []}))
        empty = self.review(receipts=path, witness_key=public)
        self.assertTrue(empty["registration_witnessed"])
        self.assertFalse(empty["witnessed"])
        self.assertEqual(empty["witnessed_dates"], 0)
        reserved = self.reserve(253)
        receipt = sign(self.market.at(253).cutoff + timedelta(minutes=1), reserved)
        data = {"format": 1, "study_id": self.study_id, "registration": sign(self.base.evidence.cutoff),
                "captures": [receipt]}
        path.write_text(json.dumps(data))
        report = self.review(receipts=path, witness_key=public)
        self.assertTrue(report["witnessed"])
        self.assertFalse(report["verified_forward"])
        self.assertIsNone(report["disjoint"]["economics"])
        for clock in (self.market.at(253).cutoff, self.market.evidence._source.calendar[self.days[254]].opening):
            data["captures"] = [sign(clock, reserved)]
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                self.review(receipts=path, witness_key=public)

    def test_cli_and_pinned_settings(self):
        args = ["--evidence", str(self.evidence), "--selector", "full", "--book", str(self.book),
                "--study-id", self.study_id]
        files = self.inputs(253)
        with patch("stock_pick_lab.forecasts._now", return_value=self.market.at(253).cutoff):
            result = run(parser().parse_args(["reserve-forecast", *args, "--as-of", str(self.days[253]),
                                              "--snapshot", str(files[0]), "--forecasts", str(files[1])]))
        self.assertFalse(result["reused"])
        self.assertEqual(run(parser().parse_args(["review-forecasts", *args, "--as-of", str(self.days[-1])])),
                         self.review())
        for bad in (self.market.at(263).market(selector="legacy"),
                    self.market.at(263).market(selector="full", min_turnover=1)):
            with self.assertRaises(ValueError):
                review_forecasts(bad, self.book, self.study_id)
        with self.assertRaises(ValueError):
            review_forecasts(self.market, self.book, "1" * 64)

    def test_practice_workflow_pins_synthetic_data_and_has_no_external_model(self):
        folder = self.root / "practice"
        args = parser().parse_args(["demo", "--format", "forecasts", "--market", "uk",
                                    "--output", str(folder)])
        result = run(args)
        self.assertTrue(result["synthetic"])
        with self.assertRaises(FileExistsError):
            run(args)
        report = run(parser().parse_args([
            "review-forecasts", "--evidence", str(folder / "demo.evidence.json"), "--selector", "full",
            "--as-of", result["as_of"], "--book", str(folder / "demo.forecast-book"),
            "--study-id", result["study_id"]]))
        self.assertEqual(report["recorded_dates"], 6)
        self.assertEqual(report["mature_dates"], 6)
        self.assertEqual(report["pending_dates"], 0)
        self.assertIn("synthetic_inputs", report["limitations"])
        self.assertEqual(report["decision_coverage"]["dates_with_gaps"], 0)
        self.assertFalse(report["verified_forward"])
        self.assertFalse(report["probability_available"])

    def test_changed_instrument_revisions_and_future_observations(self):
        self.reserve(253)
        previous = self.review(254)
        self.data["bars"][-2]["volume"] += 1
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        self.market = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        self.assertEqual(previous, self.review(254))
        self.data["bars"][506]["volume"] += 1
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        self.market = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        with self.assertRaisesRegex(ValueError, "Snapshot"):
            self.review()

    def test_outcome_receipt_change_updates_evidence_id_even_with_unchanged_returns(self):
        self.reserve(253)
        first_set = self.review(253)["reservation_set_id"]
        self.reserve(258)
        original = self.review()
        self.assertEqual(first_set, self.review(257)["reservation_set_id"])
        self.assertNotEqual(first_set, original["reservation_set_id"])
        self.data["bars"][-2]["received_at"] = self.data["sessions"][-1]["decision"]
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        self.market = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        revised = self.review()
        self.assertEqual(original["disjoint"], revised["disjoint"])
        self.assertNotEqual(original["evidence_id"], revised["evidence_id"])
        self.assertEqual(original["reservation_set_id"], revised["reservation_set_id"])

    def test_reprojected_receipt_clock_must_be_complete_before_audit(self):
        self.reserve(253)
        market = self.view(258)
        now = market.evidence.cutoff - timedelta(microseconds=1)
        market.evidence.cutoff = market.evidence.standard_decision = now
        with patch("stock_pick_lab.forecasts._now", return_value=now), self.assertRaisesRegex(ValueError, "completed"):
            review_forecasts(market, self.book, self.study_id)
