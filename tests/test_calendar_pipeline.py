"""Check the same calendar clock at import, replay and prospective study creation."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.study import prepare_study
from tests.test_evidence import fixture


def precise(instant, tail):
    return instant.isoformat(timespec="microseconds")[:-6] + tail + instant.isoformat()[-6:]


class CalendarPipelineTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_import_preserves_raw_receipt_text_and_rejects_false_retries(self):
        base, batch, output = (self.root / name for name in ("base", "batch", "out"))
        data = fixture("NSE", "Asia/Kolkata", "INR", count=3)
        session = data["sessions"][0]
        receipt = datetime.fromisoformat(session["open"]) - timedelta(microseconds=1)
        original = precise(receipt, "9990")
        session.update(calendar_received_at=original, calendar_known_at=session["open"],
                       calendar_expires_at=data["sessions"][1]["open"])
        base.write_text(json.dumps(data))
        session["calendar_received_at"] = precise(receipt.astimezone(UTC), "999")
        batch.write_text(json.dumps(data))
        report = extend_evidence(base, batch, output)
        self.assertEqual(report["added"], 0)
        saved = output.read_bytes()
        self.assertEqual(json.loads(saved)["sessions"][0]["calendar_received_at"], original)
        self.assertEqual(report["health"]["calendar_receipts"], 1)
        for stamp, reason in ((precise(receipt, "998"), "Conflicting sessions"),
                              (precise(datetime.fromisoformat(session["open"]), "001"), "receipt"),
                              (original[:-6] + "+05:60", "timestamp")):
            session["calendar_received_at"] = stamp
            batch.write_text(json.dumps(data))
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, reason):
                extend_evidence(base, batch, output)
            self.assertEqual(output.read_bytes(), saved)

    def test_receipt_precision_changes_visible_identity_without_backdating_it(self):
        for profile in (("XNAS", "America/New_York", "USD"), ("XTKS", "Asia/Tokyo", "JPY"),
                        ("XLON", "Europe/London", "GBP"), ("NSE", "Asia/Kolkata", "INR")):
            data = fixture(*profile, count=3)
            first, second, third = data["sessions"]
            day = date.fromisoformat(first["date"])
            cutoff = datetime.fromisoformat(first["decision"])
            first.update(calendar_known_at=second["open"], calendar_expires_at=third["decision"])

            def load(stamp, first=first, data=data, day=day):
                first["calendar_received_at"] = stamp
                return Evidence(_Manifest(data), day, None)

            with self.subTest(exchange=profile[0]):
                invisible = load(second["open"])
                self.assertEqual(invisible.input_id, load(precise(cutoff, "001")).input_id)
                self.assertEqual(load(precise(cutoff, "001")).health()["calendar_receipts"], 0)
                ordinary = load(cutoff.isoformat())
                self.assertEqual(ordinary.input_id, load(precise(cutoff, "000")).input_id)
                before = cutoff - timedelta(microseconds=1)
                visible = load(precise(before, "999"))
                self.assertEqual(visible.health()["calendar_receipts"], 1)
                self.assertEqual(visible.input_id, load(precise(before.astimezone(UTC), "99900")).input_id)
                self.assertNotEqual(visible.input_id, load(precise(before, "998")).input_id)
                self.assertNotEqual(visible.input_id, load(before.isoformat()).input_id)
                self.assertNotEqual(visible.input_id, ordinary.input_id)
                self.assertFalse(visible.health()["calendar_review_current"])

    def test_prospective_plan_binds_only_receipts_through_the_base_decision(self):
        data = fixture(count=264)
        base, future = data["sessions"][252:254]
        date0 = date.fromisoformat(base["date"])
        cutoff = datetime.fromisoformat(base["decision"])
        future.update(calendar_known_at=future["open"], calendar_expires_at=data["sessions"][254]["open"])

        def plan(name, instant, tail):
            future["calendar_received_at"] = precise(instant, tail)
            market = Evidence(_Manifest(data), date0, None).market(selector="full")
            report = prepare_study(market, self.root / name, 2)
            return report["plan"]["calendar_sha256"]

        after = plan("late", cutoff, "001")
        self.assertEqual(after, plan("later", cutoff, "999"))
        self.assertNotEqual(after, plan("tie", cutoff, "000"))
        prior = cutoff - timedelta(microseconds=1)
        earlier = plan("earlier", prior, "999")
        self.assertEqual(earlier, plan("same", prior.astimezone(timezone(timedelta(hours=9))), "9990"))
        self.assertNotEqual(earlier, plan("different", prior, "998"))
        self.assertNotEqual(earlier, after)
        with self.assertRaisesRegex(ValueError, "receipt"):
            plan("late", datetime.fromisoformat(future["open"]), "001")
        self.assertEqual(json.loads((self.root / "late").read_bytes())["calendar_sha256"], after)
