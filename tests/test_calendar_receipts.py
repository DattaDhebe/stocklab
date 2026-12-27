"""Calendar-document times at and between successive decision microseconds."""

import json
import unittest
from datetime import UTC, datetime, timedelta, timezone

from stock_pick_lab.calendar_receipts import (
    PreciseReceipt,
    available_by,
    canonical,
    parse_receipt,
)
from stock_pick_lab.evidence import _clock


class CalendarReceiptTests(unittest.TestCase):
    def test_ordinary_receipts_keep_datetime_identity_and_digest_encoding(self):
        for text in ("2024-02-29T23:59:59Z", "2024-03-01T05:29:59.1+05:30",
                     "2024-02-29T20:29:59.000001-03:30", "2024-02-29T23:59:59.000000000Z",
                     "2024-02-29T23:59:59.123456000000+00:00"):
            with self.subTest(text=text):
                expected = _clock(text)
                actual = parse_receipt(text)
                self.assertIs(type(actual), datetime)
                self.assertIs(actual.tzinfo, UTC)
                self.assertEqual(actual, expected)
                self.assertEqual(hash(actual), hash(expected))
                self.assertEqual(json.dumps(actual, default=str), json.dumps(expected, default=str))
                self.assertEqual(canonical(actual), expected.isoformat())
                self.assertTrue(available_by(actual, expected))
                self.assertFalse(available_by(actual, expected - timedelta(microseconds=1)))

    def test_cross_midnight_verification_never_rounds_the_receipt(self):
        check = datetime(2024, 3, 1, tzinfo=UTC)
        before = parse_receipt("2024-02-29T23:59:59.999999999Z")
        after = parse_receipt("2024-03-01T05:30:00.000000001+05:30")
        self.assertFalse(available_by(before, check - timedelta(microseconds=1)))
        self.assertTrue(available_by(before, check))
        self.assertFalse(available_by(after, check.astimezone(timezone(-timedelta(hours=4)))))
        self.assertTrue(available_by(after, check + timedelta(microseconds=1)))
        self.assertEqual(canonical(before), "2024-02-29T23:59:59.999999999+00:00")
        self.assertEqual(canonical(after), "2024-03-01T00:00:00.000000001+00:00")
        self.assertEqual(json.loads(json.dumps(after, default=str)), canonical(after))
        with self.assertRaises(ValueError):
            _clock("2024-03-01T05:30:00.000000001+05:30")

    def test_offsets_and_insignificant_padding_collapse_but_distinct_instants_survive(self):
        receipt = parse_receipt("2024-03-01T00:00:00.123456100000Z")
        self.assertIsInstance(receipt, PreciseReceipt)
        equivalent = parse_receipt("2024-02-29T20:30:00.1234561-03:30")
        later = parse_receipt("2024-03-01T00:00:00.1234561000001+00:00")
        self.assertEqual(receipt, equivalent)
        self.assertEqual(len({receipt, equivalent, later}), 2)
        self.assertEqual(canonical(receipt), "2024-03-01T00:00:00.1234561+00:00")
        self.assertEqual(receipt, parse_receipt(canonical(receipt)))
        with self.assertRaises(AttributeError):
            receipt.remainder = "2"

    def test_no_digit_limit_or_binary_conversion(self):
        digits = "123456" + "0" * 5000 + "1"
        receipt = parse_receipt(f"2025-01-02T09:00:00.{digits}000+09:00")
        self.assertEqual(canonical(receipt), f"2025-01-02T00:00:00.{digits}+00:00")
        self.assertFalse(available_by(receipt, _clock("2025-01-02T00:00:00.123456Z")))
        self.assertTrue(available_by(receipt, _clock("2025-01-02T00:00:00.123457Z")))

    def test_strict_timestamps_and_offset_aware_comparisons(self):
        for bad in (None, False, [], "", "2025-01-01T01:02:03.1234567", "2025-01-01T01:02:03.1234567z",
                    "2025-01-01T01:02:03.1234567Z ", "2025-01-01T01:02:03.1234567.1Z",
                    "2025-01-01T01:02:03.123456７Z", "2025-01-01 01:02:03.1234567Z",
                    "2025-01-01T01:02:03,1234567Z", "2025-01-01T01:02.1234567Z",
                    "2025-01-01T01:02:03.1234567+23:60", "2025-01-01T01:02:03.1234567+24:00",
                    "2025-02-29T01:02:03.1234567Z", "2025-01-01T01:02:60.1234567Z",
                    "0001-01-01T00:00:00.0000001+00:01", "9999-12-31T23:59:59.9999999-01:00"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_receipt(bad)
        for text in ("2025-01-01T01:02:03Z", "2025-01-01T01:02:03.1234567Z"):
            for bad in (None, datetime(2025, 1, 1), "2025-01-01T01:02:03Z"):
                with self.subTest(text=text, bad=bad), self.assertRaises(ValueError):
                    available_by(parse_receipt(text), bad)
