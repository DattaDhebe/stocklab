"""Raw share counts must be trustworthy before sizing or observing a sale."""

import unittest
from decimal import Decimal

from stock_pick_lab.economics import _check_capacity, _fill, _size, _terms
from tests.test_economics import Tape


class EconomicVolumeTest(unittest.TestCase):
    def setUp(self):
        self.tape = Tape()
        self.terms = _terms(self.tape, None, 100000)
        self.day, *self.period = self.tape.sessions[-6:]

    def test_raw_signal_and_frozen_reservation_are_checked_before_sizing(self):
        row = self.tape.rows[0]
        for value in (True, -1, 100000.5, 20000.0, 10**18, None, "20000"):
            with self.subTest(value=value):
                self.tape.edit(0, volume=value)
                with self.assertRaisesRegex(ValueError, "volume"):
                    self.tape.capture()
                self.tape.edit(0, volume=20000)
                with self.assertRaisesRegex(ValueError, "volume"):
                    _size(self.tape, dict(row, volume=value), self.day, self.terms, Decimal(10000))
                plan, = self.tape.capture()["choices"]
                with self.assertRaisesRegex(ValueError, "volume"):
                    _fill(self.tape, dict(plan, volume=value), self.day, self.period, self.terms)

    def test_bad_report_withholds_the_sale_and_preserves_observed_purchase(self):
        for offset in (1, 2, 5):
            for value in (True, -1, 100000.5, 20000.0, 10**18, None, float("nan")):
                with self.subTest(offset=offset, value=value):
                    tape = Tape()
                    tape.edit(offset, volume=value)
                    sale = tape.outcome()
                    self.assertEqual((sale["status"], sale["reason"]), ("unresolved", "invalid_volume"))
                    self.assertEqual(sale["date"], self.period[offset-1].isoformat())
                    self.assertEqual(sale["entry"] is not None, offset > 1)
                    for field in ("exit", "net_pct", "sale_above_entry", "label_available_at"):
                        self.assertIsNone(sale[field])

    def test_bad_volume_after_stop_cannot_overwrite_an_observed_sale(self):
        self.tape.edit(2, low=95)
        original = self.tape.outcome()
        self.assertIsNotNone(original["exit"])
        self.tape.edit(3, volume=True)
        self.assertEqual(self.tape.outcome(), original)

    def test_zero_is_a_valid_count_and_the_18_digit_boundary_is_inclusive(self):
        self.tape.edit(1, volume=0)
        self.assertEqual(self.tape.outcome()["entry_blocker"], "locked")
        self.tape.edit(1, volume=10**18 - 1)
        self.assertIsNotNone(self.tape.outcome()["exit"])
        self.tape.edit(0, volume=0)
        self.assertEqual(self.tape.outcome()["entry_blocker"], "prior_volume")

    def test_invalid_benchmark_volume_cannot_support_a_paired_return(self):
        self.tape.edit(3, key=self.tape.benchmark, volume=True)
        self.assertIsNone(self.terms.benchmark_return(self.tape, self.period))
        self.assertIsNotNone(self.tape.outcome()["exit"])

    def test_capacity_receipt_cannot_assert_oversized_reported_volume(self):
        capacity = self.tape.outcome()["exit_capacity"]
        _check_capacity(capacity)
        with self.assertRaisesRegex(ValueError, "session volume"):
            _check_capacity(dict(capacity, reported_volume=10**18, available_shares=10**16))
