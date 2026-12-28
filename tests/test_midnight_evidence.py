"""Synthetic venue clocks crossing UTC midnight and a repeated local midnight."""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.minute_panel import parse_panel
from stock_pick_lab.quotes import _compare
from tests.test_evidence import fixture
from tests.test_minute_panel import fixture as minute_fixture
from tests.test_minute_panel import last
from tests.test_quotes import reports

_NY = "America/New_York"
_ROLLBACK = "America/St_Johns"
_UTC_EVENING = datetime(2006, 10, 29, 23, tzinfo=UTC)
_REPEATED = datetime(2006, 10, 29, 2, 30, tzinfo=UTC)


def _daily(start, zone):
    data = fixture(count=1)
    data["timezone"] = zone
    day = start.astimezone(ZoneInfo(zone)).date()
    data["listings"][0].update({"from": "2006-10-01", "known_at": "2006-10-02T01:30:00Z"})
    close = start + timedelta(minutes=110)
    data["sessions"][0].update(date=str(day), open=start.isoformat(), close=close.isoformat(),
                               decision=(close + timedelta(minutes=5)).isoformat(), actions_reviewed_at=close.isoformat())
    for bar in data["bars"]:
        bar.update(date=str(day), received_at=(close + timedelta(minutes=1)).isoformat())
    return day, data


def _minutes(start, zone):
    panel = minute_fixture()
    panel["timezone"] = zone
    day = start.astimezone(ZoneInfo(zone)).date()
    panel["test_start"] = str(day)
    for lag, session in enumerate(reversed(panel["sessions"])):
        opened = start if not lag else datetime(day.year, day.month, day.day, 12, tzinfo=UTC) - timedelta(days=lag)
        session.update(start=opened.isoformat(), end=(opened + timedelta(minutes=110)).isoformat())
    return panel


class MidnightEvidenceTests(unittest.TestCase):
    def test_either_side_of_a_repeated_midnight_can_hide_another_local_date(self):
        # At 02:31 UTC St John's returned from Oct 29 to Oct 28 for 59 minutes.
        # Both segment endpoints match, but the intervening bars belong to another day.
        for start in (_REPEATED - timedelta(hours=1), _REPEATED):
            day, data = _daily(start, _ROLLBACK)
            with self.subTest(start=start, source="daily"), self.assertRaisesRegex(ValueError, "local date"):
                Evidence(_Manifest(data), day, None)
            with self.subTest(start=start, source="minutes"), self.assertRaisesRegex(ValueError, "segments"):
                parse_panel(_minutes(start, _ROLLBACK))

    def test_separate_quote_hours_cannot_return_to_a_previous_date(self):
        day, data = _daily(_REPEATED + timedelta(hours=3), _ROLLBACK)
        data["sessions"][0].update(quote_open=_REPEATED.isoformat(), quote_close=data["sessions"][0]["close"],
                                   calendar_known_at="2006-10-01T00:00:00Z",
                                   calendar_expires_at="2006-11-01T00:00:00Z")
        with self.assertRaisesRegex(ValueError, "quote hours"):
            Evidence(_Manifest(data), day, None)

    def test_history_delay_cannot_extend_the_decision_across_another_local_date(self):
        day, data = _daily(_REPEATED - timedelta(hours=3), _ROLLBACK)
        data["sessions"][0]["history_ready_at"] = (_REPEATED + timedelta(minutes=10)).isoformat()
        with self.assertRaisesRegex(ValueError, "daily history time"):
            Evidence(_Manifest(data), day, None)

    def test_segment_ending_at_midnight_keeps_its_later_closing_receipt(self):
        midnight = datetime(2006, 10, 30, 5, tzinfo=UTC)
        data = _minutes(midnight - timedelta(minutes=110), _NY)
        last(data)[-1][-1] = 1
        panel = parse_panel(data)
        self.assertEqual(panel.sessions[-1].date, "2006-10-29")
        self.assertEqual(panel.latest_receipt, midnight + timedelta(microseconds=1))

    def test_utc_midnight_and_a_repeated_hour_on_the_same_local_day_remain_valid(self):
        for start in (_UTC_EVENING, datetime(2006, 10, 29, 5, tzinfo=UTC)):
            day, data = _daily(start, _NY)
            with self.subTest(start=start):
                market = Evidence(_Manifest(data), day, None).market()
                panel = parse_panel(_minutes(start, _NY))
                self.assertEqual(panel.sessions[-1].date, str(day))
                self.assertEqual(panel.latest_receipt, start + timedelta(minutes=110))
                pair = reports()
                pair["session"] = str(day)
                event = start + timedelta(minutes=59, seconds=59)
                for side in ("primary", "secondary"):
                    pair[side]["reported_at"] = (event + timedelta(seconds=2)).isoformat()
                    pair[side]["quotes"][0].update(event_at=event.isoformat(),
                                                 received_at=(event + timedelta(seconds=1)).isoformat())
                with patch("stock_pick_lab.quotes.datetime") as clock:
                    clock.now.return_value = market.evidence.cutoff
                    for extra, expected in ((0, "within_tolerance"), (1, "withheld")):
                        pair["compared_at"] = (event + timedelta(seconds=90, microseconds=extra)).isoformat()
                        result = _compare(pair, market, Decimal(2))
                        self.assertEqual(result["status"], expected)
                        if extra:
                            self.assertIn("primary_event_stale", result["rows"][0]["reasons"])

    def test_untimed_filing_never_inherits_a_receipt_across_utc_midnight(self):
        day, data = _daily(_UTC_EVENING, _NY)
        decision = data["sessions"][0]["decision"]
        item = {"ticker": "XNAS:007.A", "issuer": "CITY", "period": "quarter", "currency": "USD",
                "scope": "group", "basis": "local", "period_end": str(day), "published_at": str(day),
                "received_at": "2006-10-30T00:00:00Z", "reviewed_at": decision, "revenue": 120}
        data["filings"] = [item]
        with self.assertRaisesRegex(ValueError, "timestamp"):
            _Manifest(data)
        item["published_at"] = "2006-10-29T23:59:59Z"
        source = _Manifest(data)
        evidence = Evidence(source, day, None)
        self.assertEqual(evidence.facts[item["ticker"]]["filing"]["known_at"], decision)
        earlier = Evidence(source, day, evidence.cutoff - timedelta(microseconds=1))
        self.assertIsNone(earlier.facts[item["ticker"]]["filing"])
