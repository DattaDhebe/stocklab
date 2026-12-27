"""Check economic snapshot bytes against the forecast reader's exact boundary."""

import hashlib
import json
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import validation
from stock_pick_lab.data import Bar
from stock_pick_lab.research import LOOKBACK, Market
from stock_pick_lab.snapshot import capture, evaluate


class SnapshotSizeTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        start = date(2024, 1, 1)
        bars = []
        for i in range(LOOKBACK + 5):
            day = start + timedelta(days=i)
            for symbol, price in (("UP", 100 + i / 10), ("DOWN", 200 - i / 10)):
                bars.append(Bar(day, "XTKS", symbol, price, price + 1, price - 1, price, 20000))
        self.base = Market(bars, start + timedelta(days=LOOKBACK - 1))
        self.later = Market(bars, bars[-1].date)

    def save(self, path):
        with patch("stock_pick_lab.snapshot.datetime") as clock:
            clock.now.return_value = datetime(2024, 10, 1, tzinfo=UTC)
            return capture(self.base, path, economic=True)

    def test_compact_bytes_preserve_complete_record_and_digest(self):
        path = self.root / "economic.json"
        summary = self.save(path)
        raw = path.read_bytes()
        saved = json.loads(raw)
        self.assertEqual(raw, json.dumps(saved, sort_keys=True, separators=(",", ":")).encode() + b"\n")
        self.assertEqual(summary["forecast_input"], {
            "bytes": len(raw), "limit_bytes": validation._LIMIT, "within_limit": True})
        self.assertNotIn("forecast_input", saved)
        self.assertEqual(saved["format"], 2)
        self.assertEqual(saved["candidates"], self.base.candidates(LOOKBACK - 1))
        digest = saved.pop("record_sha256")
        self.assertEqual(digest, summary["record_sha256"])
        encoded = json.dumps(saved, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(digest, hashlib.sha256(encoded).hexdigest())
        self.assertNotIn("forecast_input", evaluate(self.later, path))
        with self.assertRaises(FileExistsError):
            self.save(path)
        self.assertEqual(path.read_bytes(), raw)

    def test_boundary_includes_final_lf_and_oversize_remains_replayable(self):
        reference = self.root / "reference.json"
        self.save(reference)
        size = reference.stat().st_size
        for limit in (size, size - 1):
            path = self.root / f"limit-{limit}.json"
            with self.subTest(limit=limit), patch.object(validation, "_LIMIT", limit):
                summary = self.save(path)
                self.assertEqual(summary["forecast_input"], {
                    "bytes": size, "limit_bytes": limit, "within_limit": limit == size})
                self.assertEqual(path.read_bytes(), reference.read_bytes())
                if limit == size:
                    self.assertEqual(validation._read(path)["record_sha256"], summary["record_sha256"])
                else:
                    with self.assertRaises(ValueError):
                        validation._read(path)
                self.assertEqual(evaluate(self.later, path)["status"], "evaluated")

    def test_format_one_retains_native_pretty_json_and_original_summary(self):
        path = self.root / "legacy.json"
        summary = capture(self.base, path)
        raw = path.read_bytes()
        saved = json.loads(raw)
        self.assertEqual(saved["format"], 1)
        self.assertNotIn("forecast_input", summary)
        self.assertNotIn("forecast_input", saved)
        pretty = json.dumps(saved, indent=2) + "\n"
        self.assertEqual(raw, pretty.replace("\n", os.linesep).encode())
