"""Evidence receipts must describe the files that are still available at publication."""

import hashlib
import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import collection
from stock_pick_lab.stable_input import Snapshot, read_snapshot, verify_snapshots
from tests.test_evidence import fixture


class CollectionStabilityTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.base = self.root / "old.json"
        self.batch = self.root / "batch.json"
        self.dest = self.root / "new.json"
        data = fixture(count=4)
        base = dict(data, sessions=data["sessions"][:-1], bars=data["bars"][:-2])
        self.base.write_bytes(json.dumps(base).encode("utf-8-sig") + b" ")
        self.batch.write_bytes(json.dumps(data).encode() + b" ")

    def extend(self):
        return collection.extend_evidence(self.base, self.batch, self.dest)

    def test_hashes_cover_exact_bytes_including_bom_and_trailing_whitespace(self):
        report = self.extend()
        for key, path in (("base_id", self.base), ("batch_id", self.batch), ("output_id", self.dest)):
            self.assertEqual(report[key], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_sources_must_still_match_after_staging_and_flushing_the_output(self):
        fsync = os.fsync
        limit = self.batch.stat().st_size + 128
        for path in (self.base, self.batch):
            original = path.read_bytes()
            for change in ("same_length", "truncated", "missing", "too_large"):
                def mutate(fd, path=path, change=change, original=original):
                    fsync(fd)
                    if change == "same_length":
                        stamp = path.stat()
                        path.write_bytes(original[:-1] + b"\n")
                        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    elif change == "truncated":
                        path.write_bytes(original[:-1])
                    elif change == "missing":
                        path.unlink()
                    else:
                        path.write_bytes(original.ljust(limit + 1))

                with self.subTest(path=path.name, change=change), patch.object(collection, "_LIMIT", limit):
                    with patch.object(os, "fsync", mutate), self.assertRaises(ValueError):
                        self.extend()
                    self.assertFalse(self.dest.exists())
                    path.write_bytes(original)
                    self.assertEqual(set(self.root.iterdir()), {self.base, self.batch})

    def test_late_change_on_identical_retry_does_not_damage_existing_output(self):
        self.extend()
        original = self.dest.read_bytes()
        link = os.link

        def change_then_link(staged, dest):
            self.batch.write_bytes(self.batch.read_bytes()[:-1] + b"\n")
            link(staged, dest)

        with patch.object(os, "link", change_then_link), self.assertRaises(ValueError):
            self.extend()
        self.assertEqual(self.dest.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.base, self.batch, self.dest})

    def test_retry_rejects_output_removed_or_replaced_during_final_source_check(self):
        self.extend()
        original = self.dest.read_bytes()
        for change in ("removed", "replaced", "truncated"):
            self.dest.write_bytes(original)
            checks = 0

            def verify(receipts, change=change):
                nonlocal checks
                checks += 1
                if checks == 2:
                    if change == "removed":
                        self.dest.unlink()
                    elif change == "replaced":
                        alternate = self.root / "replacement.json"
                        alternate.write_bytes(original[:-1] + b" ")
                        stamp = self.dest.stat()
                        os.utime(alternate, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                        alternate.replace(self.dest)
                    else:
                        self.dest.write_bytes(original[:-1])
                verify_snapshots(receipts)

            with self.subTest(change=change), patch.object(collection, "verify_snapshots", verify):
                with self.assertRaisesRegex(ValueError, "Retry output"):
                    self.extend()
                self.assertEqual(checks, 2)
                if change == "removed":
                    self.assertEqual(set(self.root.iterdir()), {self.base, self.batch})
                else:
                    self.assertEqual(set(self.root.iterdir()), {self.base, self.batch, self.dest})
                    self.assertEqual(self.dest.read_bytes(), original[:-1] + (b" " if change == "replaced" else b""))

    def test_bounded_input_checks_and_rechecks(self):
        raw = b"x" * 131072
        self.batch.write_bytes(raw)
        data, receipt = read_snapshot(self.batch, len(raw))
        self.assertEqual(raw, data)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt.sha256)
        receipt.check()
        with self.assertRaises(ValueError):
            replace(receipt, sha256=hashlib.sha256(raw[:-1] + b"y").hexdigest()).check()
        with self.assertRaises(ValueError):
            read_snapshot(self.batch, len(raw) - 1)
        with self.assertRaises(ValueError):
            read_snapshot(self.root, len(raw))
        self.batch.write_bytes(raw[:-1] + b"y")
        with self.assertRaises(ValueError):
            receipt.check()
        self.batch.unlink()
        with self.assertRaises(ValueError):
            receipt.check()

    def test_retry_checks_all_bytes_including_partial_last_chunk(self):
        original = b"x" * 131072 + b"\n"
        self.dest.write_bytes(original)
        self.assertFalse(collection._publish(self.dest, original, ()))
        with self.assertRaisesRegex(ValueError, "different"):
            collection._publish(self.dest, original[:-1] + b" ", ())
        self.assertEqual(self.dest.read_bytes(), original)

    def test_earlier_input_disappears_while_checking_later_files(self):
        _, base = read_snapshot(self.base, collection._LIMIT)
        _, batch = read_snapshot(self.batch, collection._LIMIT)
        check = Snapshot.check

        def verify(receipt):
            if receipt is batch:
                self.base.unlink()
            check(receipt)

        with patch.object(Snapshot, "check", verify), self.assertRaises(ValueError):
            verify_snapshots(iter((base, batch)))
