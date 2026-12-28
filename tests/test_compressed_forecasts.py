"""Complete local forecast histories with a plan-bound gzip encoding."""

import gzip
import hashlib
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.snapshot import _encode
from stock_pick_lab.validation import _digest
from tests import test_forecasts


class CompressedForecastTests(unittest.TestCase):
    def setUp(self):
        c = self.case = test_forecasts.ForecastTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.plain = c.book, c.study_id
        c.book = c.root / "packed"
        plan = forecasts.prepare_forecasts(c.base, c.book, 2, c.model_id, c.days[249], .46, compress=True)
        self.assertEqual(plan["plan"]["reservation_encoding"], "gzip-v1")
        c.study_id = plan["study_id"]
        self.body = c.book / f"{c.days[253]}.reservation.json.gz"
        self.receipt = c.book / f"{c.days[253]}.receipt.json"

    def test_preflight_record_retry_measure_and_compare_all_grades(self):
        c = self.case
        stamp = c.market.at(253).cutoff + timedelta(seconds=2)
        snap, scores = c.inputs(253, .5)
        with patch.object(forecasts, "_now", return_value=stamp):
            report = forecasts.forecast_status(c.view(253), c.book, c.study_id, snapshot=snap, forecasts=scores)
        self.assertTrue(report["preflight"]["ready"])
        self.assertIsNone(report["capacity"]["storage"]["savings_pct"])
        first = c.reserve(253, .5)
        packed = self.body.read_bytes()
        raw = gzip.decompress(packed)
        storage = json.loads(self.receipt.read_bytes())["storage"]
        self.assertEqual(storage, {"encoding": "gzip-v1", "stored_bytes": len(packed),
                                   "stored_sha256": hashlib.sha256(packed).hexdigest(),
                                   "original_bytes": len(raw), "original_sha256": hashlib.sha256(raw).hexdigest()})
        self.assertEqual(report["preflight"]["stored_bytes_estimate"], len(packed))
        self.assertEqual(first["capacity"]["used_bytes"], len(raw))
        self.assertEqual(first["capacity"]["storage"]["saved_bytes"], len(raw) - len(packed))
        self.assertEqual(set(c.book.iterdir()), {c.book / "plan.study.json", self.receipt, self.body})
        with patch("stock_pick_lab.forecast_codec.compress", side_effect=AssertionError):
            retry = c.reserve(253, .5)
            self.assertTrue(retry["reused"])
            self.assertEqual(first["reservation_id"], retry["reservation_id"])
        with self.assertRaises(ValueError):
            c.reserve(253, .49)
        c.reserve(258, None)
        report = c.review()
        self.assertEqual(report["mature_dates"], 2)
        self.assertFalse(report["verified_accuracy"])
        history = load_forecast_history(c.market, c.book, c.study_id)
        self.assertEqual(history._inventory.reservation_bytes, report["capacity"]["used_bytes"])
        self.assertEqual(history._inventory.stored_reservation_bytes, report["capacity"]["storage"]["stored_bytes"])
        c.book, c.study_id = self.plain
        c.reserve(253, .5)
        c.reserve(258, None)
        baseline = c.review()
        self.assertEqual(report["disjoint"], baseline["disjoint"])
        self.assertNotIn("storage", baseline["capacity"])

    def test_no_alternate_file_or_unfinished_receipt(self):
        c = self.case
        c.reserve(253)
        for path in (self.body.with_suffix(""), self.receipt.with_suffix(".pending")):
            path.write_bytes(b"")
            with self.assertRaises(ValueError):
                c.review()
            path.unlink()
        self.body.unlink()
        with self.assertRaises(ValueError):
            load_forecast_history(c.market, c.book, c.study_id)

    def test_enforce_both_digests_and_sizes_even_with_rebuilt_inventory(self):
        c = self.case
        c.reserve(253)
        original = json.loads(self.receipt.read_bytes())
        for key, value in (("encoding", "plain"), ("original_bytes", True), ("stored_bytes", 0),
                           ("original_bytes", forecasts._LIMIT + 1), ("original_sha256", "a" * 64),
                           ("stored_sha256", "b" * 64), ("extra", None), ("original_bytes", 200)):
            with self.subTest(key=key, value=value):
                self.remark(original, **{key: value})
                with self.assertRaises(ValueError):
                    c.review()

    def remark(self, original, **updates):
        marker = {k: v for k, v in original.items() if k != "receipt_sha256"}
        marker["storage"] = {**marker["storage"], **updates}
        self.receipt.write_bytes(_encode({**marker, "receipt_sha256": _digest(marker)}) + b"\n")

    def test_stored_digest_before_inflate_and_no_alternative_serializations(self):
        c = self.case
        c.reserve(253)
        packed = self.body.read_bytes()
        raw = gzip.decompress(packed)
        marker = json.loads(self.receipt.read_bytes())
        self.body.write_bytes(packed[:-1] + bytes([packed[-1] ^ 1]))
        with patch("stock_pick_lab.forecast_codec.decompress", side_effect=AssertionError), self.assertRaises(ValueError):
            c.review()
        for body, decoded in ((packed + gzip.compress(b""), raw), (packed + b" ", raw),
                              (gzip.compress(raw.rstrip()), raw.rstrip()), (gzip.compress(raw + b"\n"), raw + b"\n")):
            self.body.write_bytes(body)
            self.remark(marker, stored_bytes=len(body), stored_sha256=hashlib.sha256(body).hexdigest(),
                        original_bytes=len(decoded), original_sha256=hashlib.sha256(decoded).hexdigest())
            with self.assertRaises(ValueError):
                c.review()

    def test_inventory_checks_the_stored_limit_for_the_declared_original(self):
        c = self.case
        c.reserve(253)
        size = forecasts.forecast_codec.STORED_OVERHEAD + 1001
        self.body.write_bytes(b"x" * size)
        self.remark(json.loads(self.receipt.read_bytes()), original_bytes=1000, stored_bytes=size)
        with self.assertRaises(ValueError):
            forecasts.forecast_status(c.market, c.book, c.study_id)

    def test_expired_during_compression_leaves_book_untouched(self):
        c = self.case
        start = c.market.at(253).cutoff
        compress = forecasts.forecast_codec.compress

        def slow_compress(*args, **kwargs):
            result = compress(*args, **kwargs)
            clock.return_value = start + timedelta(seconds=301)
            return result

        with (patch.object(forecasts, "_now", return_value=start) as clock,
              patch.object(forecasts.forecast_codec, "compress", slow_compress),
              self.assertRaisesRegex(ValueError, "deadline")):
            forecasts.reserve_forecast(c.view(253), c.book, c.study_id, *c.inputs(253))
        self.assertEqual(list(c.book.iterdir()), [c.book / "plan.study.json"])

    def test_compression_failure_and_late_write_cannot_grade(self):
        c = self.case
        with patch("stock_pick_lab.forecast_codec.compress", side_effect=ValueError), self.assertRaises(ValueError):
            c.reserve(253)
        self.assertEqual(list(c.book.iterdir()), [c.book / "plan.study.json"])
        t = c.market.at(253).cutoff

        def clock():
            return t + timedelta(seconds=301) if self.receipt.exists() and self.receipt.stat().st_size else t

        with patch.object(forecasts, "_now", side_effect=clock), self.assertRaises(ValueError):
            forecasts.reserve_forecast(c.view(253), c.book, c.study_id, *c.inputs(253))
        self.assertTrue(self.receipt.with_suffix(".pending").exists())
        with self.assertRaises(ValueError):
            c.reserve(253)
        with self.assertRaises(ValueError):
            c.review()

    def test_compression_never_bypasses_logical_limit(self):
        c = self.case
        first = c.reserve(253)
        size = first["capacity"]["used_bytes"]
        self.assertLess(self.body.stat().st_size, size)
        with patch.object(forecasts, "_BYTE_LIMIT", size - 1), self.assertRaises(ValueError):
            c.review()
        with patch.object(forecasts, "_BYTE_LIMIT", size), self.assertRaises(ValueError):
            c.reserve(258)
        self.assertEqual(len(list(c.book.iterdir())), 3)

    def test_mixed_formats_and_invalid_compression_option_are_rejected(self):
        c = self.case
        path = c.root / "unexpected"
        with self.assertRaises(ValueError):
            forecasts.prepare_forecasts(c.base, path, 2, c.model_id, c.days[249], .46, compress=1)
        with self.assertRaises(ValueError):
            run(parser().parse_args(["demo", "--output", str(path), "--compress"]))
        self.assertFalse(path.exists())
        plain_book, plain_id = self.plain
        (plain_book / self.body.name).write_bytes(b"x")
        with self.assertRaises(ValueError):
            forecasts.forecast_status(c.market, plain_book, plain_id)
