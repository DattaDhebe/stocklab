"""Keep receipt instants exact even when feeds print nanosecond fields."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from stock_pick_lab.collection import _claim
from stock_pick_lab.evidence import Evidence, _clock, _Manifest
from stock_pick_lab.forecasts import reserve_forecast
from stock_pick_lab.intraday import audit_intraday, demo_intraday
from stock_pick_lab.snapshot import _record, _verified_snapshot
from stock_pick_lab.study import _verify
from tests import test_forecasts
from tests.test_evidence import fixture


class ReceiptClockTests(unittest.TestCase):
    def test_equivalent_instants_cross_midnight_without_rounding(self):
        expected = datetime(2024, 2, 29, 23, 59, 59, 123456, tzinfo=UTC)
        for text in ("2024-02-29T23:59:59.123456Z", "2024-02-29T23:59:59.123456000Z",
                     "2024-03-01T05:29:59.123456000000+05:30", "2024-02-29T20:29:59.1234560-03:30"):
            with self.subTest(text=text):
                self.assertEqual(_clock(text), expected)
                self.assertIs(_clock(text).tzinfo, UTC)
        self.assertEqual(_clock("2024-02-29T00:00:00.000000000Z").microsecond, 0)
        self.assertEqual(_clock("2024-02-29T00:00:00.1Z").microsecond, 100000)

    def test_submicroseconds_bad_syntax_and_out_of_range_instants_are_errors(self):
        for text in (None, [], True, "2024-01-01T10:00:00.123456001Z",
                     "2024-01-01T10:00:00.0000000000001+00:00", "2024-01-01T10:00:00.9999999Z",
                     "2024-01-01T10:00:00.Z", "2024-01-01T10:00:00,1Z",
                     "2024-01-01T10:00:00+23:60", "2024-01-01T10:00:00-24:00",
                     "2024-01-01T10:00:00+00:00:00", "2024-01-01T10:00:00",
                     "2024-01-01 10:00:00Z", "2024-01-01T10:00Z", "2024-01-01T10:00:60Z",
                     "2023-02-29T10:00:00.0000000Z", "0001-01-01T00:00:00+00:01",
                     "9999-12-31T23:59:59.999999000-23:59"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                _clock(text)

    def test_exact_cutoff_and_collection_retries_preserve_the_prefix(self):
        day = date(2025, 1, 5)
        data = fixture(count=1)
        session, quote = data["sessions"][0], data["bars"][0]
        session["decision"] = quote["received_at"] = "2025-01-05T17:05:00.123456Z"
        expected = Evidence(_Manifest(data), day, None)
        claim = _claim("bars", quote)
        session["decision"] = "2025-01-05T12:05:00.123456000-05:00"
        quote["received_at"] = "2025-01-05T22:35:00.123456000+05:30"
        actual = Evidence(_Manifest(data), day, None)
        self.assertEqual(actual.input_id, expected.input_id)
        self.assertEqual(actual.received[quote["ticker"]][day], actual.cutoff)
        self.assertEqual(_claim("bars", quote), claim)
        quote["received_at"] = "2025-01-05T17:05:00.123457000Z"
        later = Evidence(_Manifest(data), day, None)
        self.assertNotIn(day, later.received.get(quote["ticker"], {}))
        quote["received_at"] = "2025-01-05T17:05:00.123456001Z"
        with self.assertRaises(ValueError):
            _Manifest(data)
        with self.assertRaises(ValueError):
            _claim("bars", quote)

    def test_intraday_receipt_boundary_and_whole_minutes_across_venues(self):
        for venue in ("india", "japan", "uk", "us"):
            data = demo_intraday(venue)
            decision = data["decision_utc"][:-6]
            data["decision_utc"] = decision + ".123456000Z"
            data["signal_end"] = data["signal_end"][:-6] + ".000000000" + data["signal_end"][-6:]
            bar = data["minutes"][-1]
            bar["received_at"] = decision + ".123456000+00:00"
            with self.subTest(venue=venue):
                audited = audit_intraday(data)
                self.assertEqual(audited["decision_utc"], decision + ".123456+00:00")
                for tail in (".123456001Z", ".123457000Z"):
                    bar["received_at"] = decision + tail
                    with self.assertRaises(ValueError):
                        audit_intraday(data)

    def test_snapshot_and_forecast_grammar_stays_narrow_even_with_a_fresh_digest(self):
        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        market = case.view(253)
        decision = market.evidence.cutoff
        snapshot, request = case.inputs(253)
        forecast = json.loads(request.read_bytes())
        for suffix in ("Z", ".123456000+00:00", ".123456001+00:00"):
            stamp = decision.isoformat()[:-6] + suffix
            record = _record(market, market.as_of, stamp, 3, 5, None, economic=True)
            snapshot.write_text(json.dumps(record), encoding="utf-8")
            forecast["record_sha256"] = record["record_sha256"]
            request.write_text(json.dumps(forecast), encoding="utf-8")
            with self.subTest(stamp=stamp):
                with self.assertRaises(ValueError):
                    _verified_snapshot(market, snapshot)
                now = decision + timedelta(seconds=1)
                with patch("stock_pick_lab.forecasts._now", return_value=now), self.assertRaises(ValueError):
                    reserve_forecast(market, case.book, case.study_id, snapshot, request)

    @unittest.skipUnless(test_forecasts.Ed25519PrivateKey, "Install the witness extra")
    def test_signed_receipts_retain_the_original_utc_wire_format(self):
        key = test_forecasts.Ed25519PrivateKey.generate()
        study = "a" * 64
        for suffix in ("Z", ".123456000+00:00", ".123456001+00:00"):
            time = "2025-01-05T17:05:00" + suffix
            message = f"stock-pick-lab/study-v1/{study}/registration/{time}".encode("ascii")
            receipt = {"seen_utc": time, "signature": key.sign(message).hex()}
            with self.subTest(time=time), self.assertRaises(ValueError):
                _verify(key.public_key(), study, receipt, registration=True)
