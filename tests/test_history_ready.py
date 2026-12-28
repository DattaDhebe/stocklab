"""Use the declared history delivery floor at both ends of a forecast window."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.forecast_calendar import forecast_calendar
from stock_pick_lab.forecasts import (
    forecast_status,
    prepare_forecasts,
    reserve_forecast,
)
from stock_pick_lab.snapshot import _record, capture, evaluate
from tests.test_evidence import fixture

TICK = timedelta(microseconds=1)


def view(data, index, clock=None):
    day = date.fromisoformat(data["sessions"][index]["date"])
    return Evidence(_Manifest(data), day, clock).market(selector="full")


def delay(row, minutes=40):
    local = datetime.fromisoformat(row["decision"]) + timedelta(minutes=minutes)
    row["history_ready_at"] = local.isoformat()
    return local.astimezone(UTC)


class DailyHistoryTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)

    def test_signal_and_terminal_require_their_own_local_release(self):
        for exchange, zone, currency in (("NSE", "Asia/Kolkata", "INR"), ("XTKS", "Asia/Tokyo", "JPY"),
                                         ("XLON", "Europe/London", "GBP"), ("XNAS", "America/New_York", "USD")):
            with self.subTest(exchange=exchange):
                data = fixture(exchange, zone, currency, count=259)
                signal, end = delay(data["sessions"][253]), delay(data["sessions"][258], 60)
                market = view(data, 253)
                report = forecast_calendar(market)
                self.assertEqual(report["decision_utc"], signal.isoformat())
                self.assertEqual(report["horizons"]["direction"]["followup"]["decision_utc"], end.isoformat())
                path = self.folder / exchange
                with patch("stock_pick_lab.snapshot.datetime", wraps=datetime) as clock:
                    clock.now.return_value = signal - TICK
                    with self.assertRaisesRegex(ValueError, "precedes"):
                        capture(market, path, economic=True)
                    self.assertFalse(path.exists())
                    clock.now.return_value = signal
                    original = capture(market, path, economic=True)
                    self.assertEqual(original["capture_timing"]["horizon_decision_utc"], end.isoformat())
                    terminal = view(data, 258)
                    clock.now.return_value = end - TICK
                    with self.assertRaisesRegex(ValueError, "valuation cutoff"):
                        evaluate(terminal, path)
                    clock.now.return_value = end
                    self.assertEqual(evaluate(terminal, path)["status"], "evaluated")
                for i, ready in ((253, signal), (258, end)):
                    with self.assertRaisesRegex(ValueError, "daily history"):
                        view(data, i, ready - TICK)
                    self.assertEqual(view(data, i, ready).evidence.cutoff, ready)

    def test_later_calendar_decision_wins_and_each_component_is_pinned(self):
        data = fixture(count=259)
        base = view(data, 252)
        original = view(data, 253)
        self.assertNotIn("history_ready_utc", forecast_calendar(original))
        plan = prepare_forecasts(base, self.folder / "plan", 1, "b" * 64, base.as_of, .5)
        ready = delay(data["sessions"][253], -2)
        changed = view(data, 253)
        report = forecast_calendar(changed)
        self.assertEqual(changed.evidence.cutoff, original.evidence.cutoff)
        self.assertEqual(report["history_ready_utc"], ready.isoformat())
        self.assertEqual(report["configured_decision_utc"], original.evidence.cutoff.isoformat())
        self.assertNotEqual(original.evidence.input_id, changed.evidence.input_id)
        self.assertEqual(base.evidence.input_id, view(data, 252).evidence.input_id)
        with self.assertRaisesRegex(ValueError, "calendar changed"):
            forecast_status(changed, self.folder / "plan", plan["study_id"])
        data["sessions"][253]["history_ready_at"] = ready.isoformat()
        self.assertEqual(view(data, 253).evidence.input_id, changed.evidence.input_id)

    def test_terminal_change_is_bound_even_when_history_determines_the_deadline(self):
        data = fixture(count=259)
        row = data["sessions"][258]
        ready = delay(row)
        market = view(data, 253)
        path = self.folder / "original.json"
        capture(market, path, economic=True)
        prior = path.read_bytes()
        row["decision"] = row["close"]
        changed = view(data, 258)
        self.assertEqual(changed.evidence.cutoff, ready)
        with self.assertRaisesRegex(ValueError, "changed"):
            evaluate(changed, path)
        self.assertEqual(prior, path.read_bytes())

    def test_history_schedule_does_not_backdate_missing_bars(self):
        data = fixture(count=254)
        ready = delay(data["sessions"][-1])
        stock = data["bars"][-2]
        stock["received_at"] = (ready + TICK).isoformat()
        late = view(data, -1)
        self.assertFalse(late.health()["latest_session_matches_cutoff"])
        stock["received_at"] = ready.isoformat()
        self.assertTrue(view(data, -1).health()["latest_session_matches_cutoff"])

    def test_later_copy_cannot_repair_an_early_snapshot(self):
        data = fixture(count=259)
        ready = delay(data["sessions"][253])
        base, market = view(data, 252), view(data, 253)
        book = self.folder / "plan"
        study = prepare_forecasts(base, book, 1, "a" * 64, base.as_of, .5)["study_id"]
        saved = list(book.iterdir())
        with patch("stock_pick_lab.forecasts._now", return_value=ready - TICK):
            status = forecast_status(base, book, study)["recording"]
            self.assertEqual((status["state"], status["not_before_utc"]), ("wait_for_decision", ready.isoformat()))
        source = _record(market, market.as_of, (ready - TICK).isoformat(), 3, 5, None, economic=True)
        copied = self.folder / "copy.json"
        copied.write_text(json.dumps(source))
        request = self.folder / "request.json"
        request.write_text("{}")
        with (patch("stock_pick_lab.forecasts._now", return_value=ready + TICK),
              self.assertRaisesRegex(ValueError, "Invalid capture")):
            reserve_forecast(market, book, study, copied, request)
        self.assertEqual(list(book.iterdir()), saved)

    def test_calendar_expiry_at_release_blocks_the_window(self):
        data = fixture(count=259)
        row = data["sessions"][258]
        due = delay(row)
        row.update(calendar_known_at=data["sessions"][0]["open"], calendar_expires_at=due.isoformat())
        self.assertEqual(forecast_calendar(view(data, 253))["horizons"]["direction"]["review"], "unavailable")
        self.assertFalse(view(data, 258).evidence.calendar_current)
        row["calendar_expires_at"] = (due + TICK).isoformat()
        self.assertTrue(view(data, 258).evidence.calendar_current)

    def test_invalid_clocks_cannot_change_the_schedule(self):
        data = fixture(count=2)
        for clock in ("2025-01-05T16:00:00", "2025-01-05T16:00:00+05:30",
                      "2025-01-05T16:00:00.0000001-05:00", "2025-01-06T00:00:00-05:00", None):
            data["sessions"][0]["history_ready_at"] = clock
            with self.assertRaises(ValueError):
                view(data, 0)
