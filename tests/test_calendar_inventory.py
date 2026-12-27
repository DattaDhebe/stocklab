"""Timing, coverage and version checks on fictional calendar reviews."""

import json
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.forecast_calendar import window_digest
from stock_pick_lab.snapshot import _execution_calendar
from stock_pick_lab.study import _calendar_rows
from tests.test_evidence import fixture

_KNOWN = "2025-01-03T12:00:00Z"
_BEFORE = "2025-01-03T11:59:59.999999999Z"
_AFTER = "2025-01-03T12:00:00.000000001Z"


def attach(row, count=2, version=2):
    sources = [f"notice-{i}" for i in range(count)]
    documents = [{"source_id": key, "bytes": 254, "sha256": f"{i+1:064x}", "received_at": _BEFORE}
                 for i, key in enumerate(sources)]
    review = {"version": version, "review_id": "week-one", "verified_at": _KNOWN,
              "sources": sources, "documents": documents}
    if version == 2:
        review["reviewer_id"] = "local-desk"
    row.update(calendar_known_at=_KNOWN, calendar_expires_at="2025-02-01T00:00:00Z", calendar_review=review)
    return review


def snapshot(data, index=0):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), None)


def prospective(data):
    market = snapshot(data).market()
    return (_calendar_rows(market, 3), window_digest(market, 0), _execution_calendar(market, 0, 3, None))


class InventoryTests(unittest.TestCase):
    def test_only_an_explicit_version_can_raise_the_source_limit(self):
        for version, count in ((1, 40), (2, 1), (2, 96)):
            data = fixture(count=3)
            previous = snapshot(data).input_id
            attach(data["sessions"][0], count, version)
            view = snapshot(data)
            self.assertNotEqual(previous, view.input_id)
            self.assertTrue(view.calendar_current)
            self.assertNotIn("notice-0", json.dumps(view.health()))
        for version, count in ((1, 41), (2, 97), (2, 0), (True, 1), ("2", 3), (3, 2)):
            data = fixture(count=2)
            attach(data["sessions"][0], count, version)
            with self.subTest(version=version, count=count), self.assertRaises(ValueError):
                snapshot(data)

    def test_closed_complete_document_inventory_and_byte_claims(self):
        for change in (
            lambda r: r.pop("reviewer_id"), lambda r: r.pop("review_id"), lambda r: r.pop("verified_at"),
            lambda r: r.update(reviewer_id="../person"), lambda r: r.update(version=2.0),
            lambda r: r.update(sources=["notice-0", "notice-0"]),
            lambda r: r["documents"].pop(), lambda r: r["documents"].append(r["documents"][0]),
            lambda r: r["documents"][1].update(source_id="notice-0"),
            lambda r: r["documents"][1].update(source_id="other"),
            lambda r: r["documents"][0].update(sha256="f" * 63),
            lambda r: r["documents"][0].update(sha256=r["documents"][1]["sha256"], bytes=123),
            lambda r: r["documents"][0].update(file="anywhere"),
            lambda r: r["documents"][0].update(bytes=True),
            lambda r: r["documents"][0].update(bytes=0),
            lambda r: r["documents"][0].update(bytes=10_000_001),
        ):
            data = fixture(count=1)
            change(attach(data["sessions"][0]))
            with self.subTest(change=change), self.assertRaises(ValueError):
                snapshot(data)
        data = fixture(count=1)
        review = attach(data["sessions"][0], 8)
        for document in review["documents"]:
            document["bytes"] = 8_000_000
        snapshot(data)
        review["documents"][0]["bytes"] += 1
        with self.assertRaises(ValueError):
            snapshot(data)

    def test_verification_is_a_separate_inclusive_boundary(self):
        data = fixture("XTKS", "Asia/Tokyo", "JPY", count=2)
        session = data["sessions"][0]
        review = attach(session)
        session.update(calendar_known_at="2025-01-03T13:00:00Z", calendar_received_at=_KNOWN)
        doc = review["documents"][0]
        doc["received_at"] = _KNOWN
        snapshot(data)
        for raw in (_AFTER, "2025-01-03T20:00:00.00000001+08:00", "2025-01-03T10:00:00+00:60"):
            doc["received_at"] = raw
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                snapshot(data)
        doc["received_at"] = _BEFORE
        session["calendar_received_at"] = _AFTER
        with self.assertRaises(ValueError):
            snapshot(data)
        session["calendar_received_at"] = _BEFORE
        review["verified_at"] = "2025-01-03T13:00:01Z"
        with self.assertRaises(ValueError):
            snapshot(data)
        session.pop("calendar_known_at")
        session.pop("calendar_expires_at")
        session.pop("calendar_received_at")
        with self.assertRaises(ValueError):
            snapshot(data)

    def test_reuse_never_renews_expiry_or_recovers_a_missed_open(self):
        data = fixture(count=3)
        first, second, third = data["sessions"]
        attach(first)
        attach(second)
        first["calendar_expires_at"] = second["calendar_expires_at"] = second["decision"]
        self.assertTrue(snapshot(data).calendar_current)
        view = snapshot(data, 1)
        self.assertFalse(view.calendar_current)
        self.assertFalse(view.calendar_allows_fill(view.sessions[1]))
        later = attach(third)
        later["review_id"] = "new"
        third["calendar_known_at"] = third["close"]
        view = snapshot(data, 2)
        self.assertTrue(view.calendar_current)
        self.assertFalse(view.calendar_allows_fill(view.sessions[2]))
        self.assertTrue(view.calendar_history_gap(3))
        later["review_id"] = "week-one"
        with self.assertRaises(ValueError):
            snapshot(data, 2)

    def test_conflicting_release_does_not_depend_on_session_order(self):
        data = fixture(count=2)
        attach(data["sessions"][0])
        review = attach(data["sessions"][1])
        review["sources"].reverse()
        review["documents"].reverse()
        snapshot(data, 1)
        review["documents"][0]["sha256"] = "c" * 64
        with self.assertRaises(ValueError):
            snapshot(data, 1)

    def test_new_review_id_does_not_erase_an_existing_document_conflict(self):
        data = fixture(count=2)
        attach(data["sessions"][0])
        review = attach(data["sessions"][1])
        review["review_id"] = "another"
        doc = review["documents"][0]
        doc["sha256"] = "e" * 64
        with self.assertRaises(ValueError):
            snapshot(data, 1)
        doc["source_id"] = review["sources"][0] = "amendment"
        snapshot(data, 1)
        doc.update(sha256=f"{1:064x}", bytes=255)
        with self.assertRaises(ValueError):
            snapshot(data, 1)

    def test_only_review_metadata_visible_by_the_signal_enters_prospective_digests(self):
        data = fixture(count=4)
        future = data["sessions"][2]
        review = attach(future)
        known = prospective(data)
        before, after = snapshot(data).input_id, snapshot(data, 2).input_id
        review["documents"][0]["sha256"] = "a" * 64
        self.assertEqual(snapshot(data).input_id, before)
        self.assertNotEqual(snapshot(data, 2).input_id, after)
        for left, right in zip(known, prospective(data), strict=True):
            self.assertNotEqual(left, right)
        future["calendar_known_at"] = data["sessions"][1]["decision"]
        pending = prospective(data)
        review["reviewer_id"] = "second-desk"
        self.assertEqual(prospective(data), pending)
        future["calendar_known_at"] = data["sessions"][0]["decision"]
        self.assertNotEqual(prospective(data), pending)

    def test_historical_review_digest_never_reads_a_later_review_or_mutable_metadata(self):
        data = fixture(count=2)
        first = data["sessions"][0]
        review = attach(first)
        first["calendar_known_at"] = data["sessions"][1]["open"]
        pending = snapshot(data).input_id
        original = snapshot(data, 1)
        expected = snapshot(data, 1).input_id
        review["documents"][1]["received_at"] = _KNOWN
        self.assertEqual(original.input_id, expected)
        self.assertEqual(snapshot(data).input_id, pending)
        self.assertNotEqual(snapshot(data, 1).input_id, expected)

    def test_import_normalizes_instants_and_order_but_rejects_changed_evidence(self):
        data = fixture(count=2)
        attach(data["sessions"][0])
        retry = deepcopy(data)
        review = retry["sessions"][0]["calendar_review"]
        review["documents"].reverse()
        review["sources"].reverse()
        doc = review["documents"][0]
        doc["received_at"] = "2025-01-03T12:59:59.9999999990+01:00"
        review["verified_at"] = "2025-01-03T17:30:00+05:30"
        with TemporaryDirectory() as folder:
            base, batch, output = (Path(folder) / n for n in ("base", "batch", "out"))
            base.write_text(json.dumps(data))
            batch.write_text(json.dumps(retry))
            self.assertEqual(extend_evidence(base, batch, output)["added"], 0)
            self.assertEqual(json.loads(output.read_bytes())["sessions"], data["sessions"])
            doc["bytes"] += 1
            batch.write_text(json.dumps(retry))
            with self.assertRaisesRegex(ValueError, "Conflicting sessions"):
                extend_evidence(base, batch, output)
