"""Fictional recording races around the last preflight and publication checks."""

import unittest
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab import forecasts
from tests import test_forecasts


class ReservationInventoryTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def delayed_reservation(self, module, name, expected, *, reversal=False, message="deadline"):
        case = self.case
        market = case.view(253)
        files = case.inputs(253)
        body, receipt = forecasts._paths(case.book, case.days[253])
        pending = receipt.with_suffix(".pending")
        start = market.evidence.cutoff
        now = start
        action = getattr(module, name)

        def delayed(*args, **kwargs):
            nonlocal now
            result = action(*args, **kwargs)
            now = start + timedelta(seconds=2 if reversal else 301)
            return result

        def clock():
            if reversal and pending.exists():
                return start + timedelta(seconds=1)
            return now

        with (patch.object(forecasts, "_now", side_effect=clock), patch.object(module, name, delayed),
              self.assertRaisesRegex(ValueError, message)):
            forecasts.reserve_forecast(market, case.book, case.study_id, *files)
        paths = {"body": body, "receipt": receipt, "pending": pending}
        self.assertEqual(set(case.book.iterdir()), {case.book / "plan.study.json"} | {paths[k] for k in expected})
        if expected and ("receipt" not in expected or "pending" in expected):
            with self.assertRaises(ValueError):
                case.review()
            with self.assertRaises(ValueError):
                case.reserve(253)

    def test_expired_after_verification_creates_no_artifacts(self):
        self.delayed_reservation(forecasts, "_unchanged", ())

    def test_expired_during_exclusive_open_leaves_empty_body(self):
        self.delayed_reservation(forecasts.os, "open", ("body",))
        body, = self.case.book.glob("*.reservation.json")
        self.assertEqual(body.read_bytes(), b"")

    def test_short_write_is_preserved_without_a_receipt(self):
        @contextmanager
        def short_open(*args, **kwargs):
            with open(*args, **kwargs) as stream:
                write = stream.write
                with patch.object(stream, "write", lambda data: write(data[:10])):
                    yield stream

        with (patch.object(forecasts, "open", short_open, create=True),
              self.assertRaisesRegex(OSError, "Incomplete forecast write")):
            self.case.reserve(253)
        body, = self.case.book.glob("*.reservation.json")
        self.assertEqual(body.stat().st_size, 10)
        self.assertFalse(list(self.case.book.glob("*.receipt.*")))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.case.review()

    def test_expired_during_body_sync_stops_before_receipt_preparation(self):
        with patch.object(forecasts, "_marker", side_effect=AssertionError):
            self.delayed_reservation(forecasts.os, "fsync", ("body",), message="without a receipt")

    def test_expired_while_hashing_body_cannot_start_pending_marker(self):
        self.delayed_reservation(forecasts, "_marker", ("body",))

    def test_expired_during_pending_creation_cannot_start_receipt(self):
        self.delayed_reservation(Path, "touch", ("body", "pending"))

    def test_clock_must_not_reverse_between_marker_and_pending_creation(self):
        self.delayed_reservation(forecasts, "_marker", ("body", "pending"), reversal=True, message="clock")

    def test_expired_during_final_verification_preserves_pending_marker(self):
        self.delayed_reservation(forecasts, "_confirm_writes", ("body", "pending", "receipt"))

    def test_slow_publication_reports_published_pair_and_exact_retry_is_read_only(self):
        self.delayed_reservation(Path, "unlink", ("body", "receipt"), message="published")
        case = self.case
        before = {p: p.read_bytes() for p in case.book.iterdir()}
        with patch.object(forecasts, "_save_bytes", side_effect=AssertionError):
            retry = forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *case.inputs(253))
            self.assertTrue(retry["reused"])
            with self.assertRaisesRegex(ValueError, "Changed forecast"):
                forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *case.inputs(253, .1))
        self.assertEqual(before, {p: p.read_bytes() for p in case.book.iterdir()})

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

        def after_flush(path, data, **kwargs):
            digest = save(path, data, **kwargs)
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
