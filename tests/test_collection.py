"""Append-only imports on fictional venue histories."""

import json
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import load_evidence
from tests.test_evidence import fixture


class CollectionTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.base = self.root / "old.json"
        self.batch = self.root / "batch.json"
        self.dest = self.root / "new.json"

    def prepare(self, source, skip=()):
        base = dict(source, sessions=source["sessions"][:-1],
                    bars=[b for i, b in enumerate(source["bars"][:-2]) if i not in skip])
        self.base.write_text(json.dumps(base), encoding="utf-8")
        return base

    def append(self, source):
        self.batch.write_text(json.dumps(source), encoding="utf-8")
        return extend_evidence(self.base, self.batch, self.dest)

    def test_assignment_corrections_preserve_earlier_evidence_and_retries(self):
        source = fixture("XTKS", "Asia/Tokyo", "JPY")
        sessions = source["sessions"]
        prior = self.prepare(source)
        day = date.fromisoformat(prior["sessions"][-1]["date"])
        before = load_evidence(self.base, day).input_id
        listing = source["listings"][0]
        row = {"ticker": listing["ticker"], "issuer": listing["issuer"],
               "from": sessions[-2]["date"], "known_at": sessions[-2]["decision"]}
        source["assignment_starts"] = [row]
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            self.append(source)
        self.assertFalse(self.dest.exists())
        row["known_at"] = sessions[-1]["open"]
        report = self.append(source)
        self.assertEqual(report["groups"]["assignment_starts"]["new"], 1)
        self.assertEqual(load_evidence(self.dest, day).input_id, before)
        current = load_evidence(self.dest, date.fromisoformat(sessions[-1]["date"]))
        self.assertEqual(current.assignment_from, {(listing["ticker"], listing["issuer"]): day})
        saved = self.dest.read_bytes()
        row["known_at"] = datetime.fromisoformat(row["known_at"]).astimezone(UTC).isoformat()
        self.batch.write_text(json.dumps(source), encoding="utf8")
        retry = extend_evidence(self.dest, self.batch, self.dest)
        self.assertEqual(retry["groups"]["assignment_starts"], {"received": 1, "repeated": 1, "new": 0})
        self.assertEqual(self.dest.read_bytes(), saved)

    def test_overlap_retry_and_original_decision_unchanged(self):
        for profile in [("XNAS", "America/New_York", "USD"), ("XTKS", "Asia/Tokyo", "JPY"),
                        ("XLON", "Europe/London", "GBP"), ("NSE", "Asia/Kolkata", "INR")]:
            with self.subTest(profile):
                self.dest = self.root / (profile[0] + ".json")
                source = fixture(*profile)
                prior = self.prepare(source)
                day = date.fromisoformat(prior["sessions"][-1]["date"])
                before = load_evidence(self.base, day)
                source["bars"].append(source["bars"][-1])
                report = self.append(source)
                self.assertEqual(report["added"], 3)
                self.assertEqual(report["groups"]["bars"], {"received": 411, "new": 2, "repeated": 409})
                self.assertEqual(report["health"]["rows"]["accepted"], 410)
                self.assertFalse(report["health"]["feed_verified"])
                after = load_evidence(self.dest, day)
                self.assertEqual(before.input_id, after.input_id)
                original = self.dest.stat().st_mtime_ns
                retry = self.append(source)
                self.assertEqual(retry["added"], 0)
                self.assertEqual(retry["output_id"], report["output_id"])
                self.assertEqual(self.dest.stat().st_mtime_ns, original)
                self.assertEqual(extend_evidence(self.dest, self.batch, self.dest)["added"], 0)

    def test_second_news_receipt_is_reused_across_time_zones(self):
        source = fixture("NSE", "Asia/Kolkata", "INR", count=4)
        first = source["sessions"][0]
        self.prepare(source)
        item = {"issuer": "CITY", "ticker": "NSE:007.A", "score": .4, "id": "demo",
                "published_at": first["open"], "received_at": first["close"],
                "verification_received_at": first["decision"]}
        source["sentiment"] = [item]
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            self.append(source)
        receipt = source["sessions"][-1]["decision"]
        item["verification_received_at"] = receipt
        self.assertEqual(self.append(source)["groups"]["sentiment"]["new"], 1)
        item["verification_received_at"] = datetime.fromisoformat(receipt).astimezone(UTC).isoformat()
        self.batch.write_text(json.dumps(source))
        self.assertEqual(extend_evidence(self.dest, self.batch, self.dest)["added"], 0)
        item["verification_received_at"] = "2025-01-05T12:00:00+01:60"
        self.batch.write_text(json.dumps(source))
        with self.assertRaises(ValueError):
            extend_evidence(self.dest, self.batch, self.dest)

    def test_quote_support_uses_exact_instants_for_retries_and_amendments(self):
        from tests.test_entry_reviews import review, shift, tape

        source = tape("XTKS", "Asia/Tokyo", "JPY", 1, 100)
        review(source, index=-3)
        session = source["sessions"][-2]
        session.update(quote_open=session["open"], quote_close=session["close"])
        self.prepare(source)
        original = self.base.read_bytes()
        for field in ("quote_open", "quote_close"):
            session[field] = shift(session[field])
        result = self.append(source)
        self.assertEqual(result["groups"]["sessions"]["new"], 1)
        self.assertEqual(result["groups"]["entry_reviews"]["repeated"], 1)
        self.assertEqual(extend_evidence(self.dest, self.batch, self.dest)["added"], 0)
        saved = json.loads(self.dest.read_bytes())["sessions"][-2]
        self.assertEqual(saved, json.loads(original)["sessions"][-1])
        session["quote_open"] = shift(session["open"], microseconds=1)
        with self.assertRaisesRegex(ValueError, "Conflicting sessions"):
            self.append(source)
        self.assertEqual(original, self.base.read_bytes())

    def test_equivalent_receipts_are_retries_and_never_rewrite_old_rows(self):
        source = fixture("NSE", "Asia/Kolkata", "INR", count=4)
        first = source["sessions"][0]
        first.update(calendar_received_at=first["open"], calendar_known_at=first["open"],
                     calendar_expires_at=source["sessions"][1]["open"])
        source["actions"] = [{"ticker": "NSE:007.A", "issuer": "CITY", "kind": "dividend",
                              "amount": 1, "ex_date": "2025-01-06", "known_at": first["close"]}]
        self.prepare(source)
        original = json.loads(self.base.read_text(encoding="utf-8"))
        for group in ("bars", "sessions", "actions", "listings"):
            for row in source[group]:
                for key, stamp in row.items():
                    if key.endswith("_at") or (group == "sessions" and key in {"open", "close", "decision"}):
                        row[key] = datetime.fromisoformat(stamp).astimezone(UTC).isoformat()
        source["actions"][0].update(pay_date="2025-01-08", settled_at=source["sessions"][-1]["open"])
        source["sessions"].insert(1, dict(first))
        result = self.append(source)
        self.assertEqual(result["added"], 3)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["groups"]["sessions"]["repeated"], 4)
        extended = json.loads(self.dest.read_text(encoding="utf-8"))
        self.assertEqual(extended["bars"][:-2], original["bars"])
        self.assertEqual(extended["sessions"][:-1], original["sessions"])
        self.assertEqual(extended["actions"][0]["known_at"], original["actions"][0]["known_at"])
        self.assertEqual(extend_evidence(self.dest, self.batch, self.dest)["added"], 0)

    def test_overlapping_calendar_rejects_hidden_reordering_and_invalid_offsets(self):
        source = fixture(count=4)
        self.prepare(source)
        first, second, *rest = source["sessions"]
        with self.assertRaisesRegex(ValueError, "order"):
            self.append(dict(source, sessions=[second, first, *rest]))
        # Same instant as the opening, but that local offset is impossible for the venue.
        first["open"] = "2025-01-05T10:00:00-04:00"
        with self.assertRaisesRegex(ValueError, "offset"):
            self.append(source)
        first["open"] = "2025-01-05T09:00:00-05:00"
        source["bars"][0]["received_at"] = "2025-01-05X17:01:00Z"
        with self.assertRaisesRegex(ValueError, "timestamp"):
            self.append(source)
        self.assertFalse(self.dest.exists())

    def test_ambiguous_future_action_in_base_detected_before_ex_date(self):
        source = fixture(count=4)
        split = {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split",
                 "numerator": 2, "denominator": 1, "ex_date": "2025-02-03",
                 "known_at": source["sessions"][0]["close"]}
        source["actions"] = [split, dict(split, numerator=3)]
        self.prepare(source)
        with self.assertRaisesRegex(ValueError, "action"):
            self.append(dict(source, actions=[]))
        self.assertFalse(self.dest.exists())

    def test_incomplete_settlement_cannot_borrow_an_old_payment_date(self):
        source = fixture(count=4)
        source["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend",
                              "amount": 1, "ex_date": "2025-01-06", "pay_date": "2025-01-08",
                              "known_at": source["sessions"][0]["close"]}]
        self.prepare(source)
        del source["actions"][0]["pay_date"]
        source["actions"][0]["settled_at"] = source["sessions"][3]["open"]
        with self.assertRaisesRegex(ValueError, "settlement"):
            self.append(source)
        self.assertFalse(self.dest.exists())

    def test_backdated_supplements_and_output_collision_leave_inputs_untouched(self):
        source = fixture(count=4)
        source["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend",
                              "amount": 1, "ex_date": "2025-01-06",
                              "known_at": source["sessions"][0]["close"]}]
        del source["sessions"][1]["actions_reviewed_at"]
        self.prepare(source)
        original = self.base.read_bytes()
        source["actions"][0].update(pay_date="2025-01-07", settled_at=source["sessions"][2]["open"])
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            self.append(source)
        source["actions"][0]["settled_at"] = source["sessions"][-1]["open"]
        source["sessions"][1]["actions_reviewed_at"] = source["sessions"][2]["close"]
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            self.append(source)
        source["sessions"][1]["actions_reviewed_at"] = source["sessions"][-1]["open"]
        self.batch.write_text(json.dumps(source), encoding="utf-8")
        unchanged_batch = self.batch.read_bytes()
        for collision in (self.base, self.batch):
            with self.subTest(output=collision.name), self.assertRaisesRegex(ValueError, "different"):
                extend_evidence(self.base, self.batch, collision)
        self.assertEqual(self.base.read_bytes(), original)
        self.assertEqual(self.batch.read_bytes(), unchanged_batch)
        self.assertEqual(set(self.root.iterdir()), {self.base, self.batch})

    def test_dispute_flag_keeps_clean_retries_and_cannot_rewrite_a_prior_decision(self):
        data = fixture(count=3)
        self.prepare(data)
        data["bars"][0]["disputed"] = False
        report = self.append(data)
        self.assertEqual(report["groups"]["bars"], {"received": 6, "new": 2, "repeated": 4})
        for flag, reason in ((True, "earlier decision"), (0, "price dispute")):
            self.dest = self.root / "reject.json"
            data["bars"][0]["disputed"] = flag
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, reason):
                self.append(data)
            self.assertFalse(self.dest.exists())
        data["bars"][0].update(disputed=True, received_at=data["sessions"][-1]["open"])
        report = self.append(data)
        self.assertEqual(report["health"]["rows"]["unresolved"], 2)
        self.assertEqual(report["groups"]["bars"]["new"], 3)

    def test_late_correction_conflicting_revision_and_missing_coverage(self):
        source = fixture(count=6)
        self.prepare(source, skip=(0, 1, 2, 6))
        late = dict(source["bars"][4], revision=1, volume=1234,
                    received_at=source["sessions"][-1]["open"])
        delta = dict(source, sessions=source["sessions"][-1:], bars=source["bars"][-2:] + [late])
        result = self.append(delta)
        self.assertEqual(result["health"]["rows"]["excluded"], 1)
        self.assertEqual(result["health"]["rows"]["unresolved"], 0)
        self.assertEqual(result["gaps"]["XNAS:007.A"], [
            {"first": "2025-01-05", "last": "2025-01-06", "sessions": 2},
            {"first": "2025-01-08", "last": "2025-01-08", "sessions": 1}])
        self.assertEqual(result["gaps"]["INDEX:LOCAL"][0]["sessions"], 1)
        self.dest = self.root / "conflict.json"
        delta["bars"].append(dict(late, volume=500))
        result = self.append(delta)
        self.assertEqual(result["health"]["rows"]["unresolved"], 3)
        self.assertIn("price_conflict", result["health"]["blocked"]["XNAS:007.A"])

    def test_cannot_backfill_or_change_profiles_even_on_retry(self):
        source = fixture(count=3)
        self.prepare(source, skip=(2,))
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            self.append(source)
        source["bars"][2]["received_at"] = source["sessions"][-1]["open"]
        for key, value in [("source_id", "other"), ("synthetic", False), ("lot_size", True),
                           ("currency", "GBP"), ("buy_tax_bps", 10), ("calendar_id", "other")]:
            with self.subTest(key), self.assertRaisesRegex(ValueError, "profile"):
                self.append(dict(source, **{key: value}))
        self.assertFalse(self.dest.exists())
        self.append(source)
        old = self.dest.read_bytes()
        source["bars"][-1]["volume"] += 1
        with self.assertRaisesRegex(ValueError, "different"):
            self.append(source)
        self.assertEqual(self.dest.read_bytes(), old)

    def test_settlement_and_late_action_review_without_rewriting_history(self):
        source = fixture(count=4)
        source["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend",
                              "amount": 1, "ex_date": "2025-01-06",
                              "known_at": source["sessions"][0]["close"]}]
        del source["sessions"][2]["actions_reviewed_at"]
        self.prepare(source)
        source["actions"][0].update(pay_date="2025-01-08", settled_at=source["sessions"][3]["open"])
        source["sessions"][2]["actions_reviewed_at"] = source["sessions"][3]["open"]
        report = self.append(source)
        self.assertEqual(report["updated"], 2)
        self.assertEqual(report["health"]["unreviewed_sessions"], 0)
        day = date(2025, 1, 7)
        self.assertEqual(load_evidence(self.base, day).input_id, load_evidence(self.dest, day).input_id)
        self.assertTrue(load_evidence(self.dest, date(2025, 1, 8)).actions["XNAS:007.A"][0]["settled"])
        source["actions"][0]["amount"] = 2
        with self.assertRaisesRegex(ValueError, "action"):
            self.append(source)

    def test_malformed_file_rejected_without_output(self):
        source = fixture(count=3)
        self.prepare(source)
        self.batch.write_text('{"version":1,"version":1}', encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            extend_evidence(self.base, self.batch, self.dest)
        source["sessions"][0]["decision"] = source["sessions"][1]["close"]
        with self.assertRaisesRegex(ValueError, "session"):
            self.append(source)
        self.assertFalse(self.dest.exists())

    def test_cli_matches_library(self):
        source = fixture(count=4)
        self.prepare(source)
        expected = self.append(source)
        args = parser().parse_args(["extend-evidence", "--base", str(self.base),
                                    "--batch", str(self.batch), "--output", str(self.root / "copy.json")])
        self.assertEqual(expected, run(args))
