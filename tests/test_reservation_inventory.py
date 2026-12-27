"""Fictional recording races around the last preflight and publication checks."""

import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from tests import test_forecasts


class ReservationInventoryTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_plan_replacement_after_read_is_detected_before_writing(self):
        load = forecasts._load_plan

        def replace_after_read(path):
            result = load(path)
            path.write_bytes(path.read_bytes() + b" ")
            return result

        with patch.object(forecasts, "_load_plan", replace_after_read), self.assertRaises(ValueError):
            self.case.reserve(253)
        self.assertEqual([p.name for p in self.case.book.iterdir()], ["plan.study.json"])

    def interrupted(self, change):
        case = self.case
        save = forecasts._save
        body, receipt = forecasts._paths(case.book, case.days[258])
        pending = receipt.with_suffix(".pending")

        def after_flush(path, data):
            digest = save(path, data)
            if path == receipt:
                change(body, receipt, pending)
            return digest

        with patch.object(forecasts, "_save", after_flush), self.assertRaises(ValueError):
            case.reserve(258)
        self.assertTrue(pending.is_file())
        with self.assertRaises(ValueError):
            case.reserve(258)
        with self.assertRaises(ValueError):
            case.review()

    def test_previously_complete_pair_cannot_disappear_during_receipt_flush(self):
        self.case.reserve(253)

        def lose_pair(*_):
            for path in forecasts._paths(self.case.book, self.case.days[253]):
                path.unlink()

        self.interrupted(lose_pair)

    def test_same_size_body_change_cannot_publish(self):
        self.interrupted(lambda body, *_: body.write_bytes(body.read_bytes()[:-1] + b" "))

    def test_same_size_receipt_change_cannot_publish(self):
        self.interrupted(lambda _, receipt, __: receipt.write_bytes(receipt.read_bytes()[:-1] + b" "))

    def test_another_writers_marker_is_never_cleared(self):
        self.interrupted(lambda _, __, pending: pending.write_bytes(b"other attempt"))

    def test_calendar_processing_counts_toward_the_snapshot_deadline(self):
        case = self.case
        market = case.view(253)
        snapshot, scores = case.inputs(253)
        start = market.evidence.cutoff + timedelta(seconds=299)
        calendar = forecasts.forecast_calendar

        def delayed(*args, **kwargs):
            result = calendar(*args, **kwargs)
            clock.return_value += timedelta(seconds=2)
            return result

        with (patch.object(forecasts, "_now", return_value=start) as clock,
              patch.object(forecasts, "forecast_calendar", delayed)):
            status = forecasts.forecast_status(market, case.book, case.study_id,
                                               snapshot=snapshot, forecasts=scores)
            self.assertEqual(status["checked_utc"], clock.return_value.isoformat())
            self.assertEqual(status["preflight"]["blocked_by"], ["snapshot_expired"])
            self.assertFalse(status["preflight"]["ready"])

    def test_preflight_allows_for_fractional_start_time_in_both_byte_limits(self):
        case = self.case
        market = case.view(253)
        snapshot, scores = case.inputs(253)

        def check():
            return forecasts.forecast_status(market, case.book, case.study_id,
                                             snapshot=snapshot, forecasts=scores)["preflight"]

        with patch.object(forecasts, "_now", return_value=market.evidence.cutoff) as clock:
            size = check()["reservation_bytes"]
            with patch.object(forecasts, "_BYTE_LIMIT", size):
                self.assertEqual(check()["blocked_by"], ["book_capacity"])
            with patch.object(forecasts, "_LIMIT", size + 6):
                self.assertEqual(check()["blocked_by"], ["file_too_large"])
            with patch.object(forecasts, "_BYTE_LIMIT", size + 7):
                early = check()
                self.assertTrue(early["ready"])
                self.assertEqual(early["reservation_bytes_max"], size + 7)
                clock.return_value += timedelta(microseconds=1)
                later = check()
                self.assertEqual(later["reservation_bytes"], early["reservation_bytes_max"])
                self.assertEqual(later["reservation_bytes_max"], later["reservation_bytes"])
                saved = forecasts.reserve_forecast(market, case.book, case.study_id, snapshot, scores)
                self.assertEqual(saved["capacity"]["remaining_bytes"], 0)
