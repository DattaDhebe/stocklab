"""Reviewed entry windows are a calendar diagnostic, never a replacement for a missed signal."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.forecast_calendar import forecast_calendar, recording_step
from stock_pick_lab.forecast_capacity import forecast_capacity
from tests.test_evidence import fixture

_VENUES = (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
           ("NSE", "Asia/Kolkata", "INR"), ("XTKS", "Asia/Tokyo", "JPY"))
_TICK = timedelta(microseconds=1)


def _reviewed(*venue, count=14):
    data = fixture(*venue, count=count)
    rows = data["sessions"]
    start = rows[0]["open"]
    expiry = datetime.fromisoformat(rows[-1]["decision"]) + _TICK
    for row in rows:
        row.update(calendar_received_at=start, calendar_known_at=start, calendar_expires_at=expiry.isoformat())
    return data


def _view(data, index):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), None).market()


def _windows(data, index=0, name="direction", plan=None):
    return forecast_calendar(_view(data, index), plan=plan)["horizons"][name]["reviewed_windows"]


def _step(data, index, signals, clock=None, recorded=False):
    view = _view(data, index)
    days = tuple(view.evidence._source.calendar)
    return recording_step(view, days, {days[i]: i for i in signals}, clock or view.evidence.cutoff, recorded)


class CalendarBoundaryTests(unittest.TestCase):
    def test_future_signal_cannot_advertise_an_expired_review_or_change_its_opening(self):
        for venue in _VENUES:
            with self.subTest(venue=venue[0]):
                data = _reviewed(*venue)
                sessions = data["sessions"]
                # The first future signal has a known block. The next is usable.
                sessions[1]["calendar_expires_at"] = sessions[1]["decision"]
                for now in (sessions[0]["decision"], sessions[1]["decision"]):
                    step = _step(data, 0, [1, 2], datetime.fromisoformat(now))
                    self.assertEqual(step["state"], "calendar_unavailable")
                    self.assertEqual(step["signal_date"], sessions[1]["date"])
                    self.assertEqual(step["entry_date"], sessions[2]["date"])
                deadline = datetime.fromisoformat(sessions[2]["open"]) - timedelta(seconds=30)
                self.assertEqual(_step(data, 0, [1, 2], deadline - _TICK)["state"], "calendar_unavailable")
                self.assertEqual(_step(data, 0, [1, 2], deadline)["signal_date"], sessions[2]["date"])
                sessions[1]["calendar_expires_at"] = (datetime.fromisoformat(sessions[1]["decision"])
                                                       + _TICK).isoformat()
                self.assertEqual(_step(data, 0, [1, 2])["state"], "wait_for_decision")

    def test_first_unexpired_slot_is_determined_by_dates_not_mapping_order(self):
        data = _reviewed()
        sessions = data["sessions"]
        expected = _step(data, 1, [1, 2, 3])
        self.assertEqual(expected["signal_date"], sessions[1]["date"])
        self.assertEqual(_step(data, 1, [3, 2, 1]), expected)
        next_step = _step(data, 1, [3, 2, 1], recorded=True)
        self.assertEqual(next_step["signal_date"], sessions[2]["date"])
        self.assertEqual(next_step["entry_date"], sessions[3]["date"])

    def test_original_book_status_and_capacity_agree_on_a_future_direction_deadline(self):
        data = _reviewed(count=264)
        sessions = data["sessions"]
        sessions[258]["calendar_expires_at"] = sessions[258]["decision"]
        base = _view(data, 252)
        with TemporaryDirectory() as folder:
            book = Path(folder) / "forecasts"
            study = forecasts.prepare_forecasts(base, book, 2, "1" * 64, base.sessions[249], .47, cadence=1)
            with patch.object(forecasts, "_now", return_value=base.evidence.cutoff):
                status = forecasts.forecast_status(base, book, study["study_id"])
            self.assertEqual(status["recording"]["state"], "calendar_unavailable")
            self.assertEqual(status["recording"]["entry_date"], sessions[254]["date"])
            capacity = forecast_capacity(base, windows=2, cadence=1)
            self.assertEqual(capacity["schedule"]["unavailable_dates"], 2)
            self.assertEqual(status["calendar"]["horizons"]["direction"]["reviewed_windows"]["count"], 0)
            self.assertEqual([p.name for p in book.iterdir()], ["plan.study.json"])

    def test_hidden_review_and_submicrosecond_receipt_stay_out_of_future_advice(self):
        data = _reviewed()
        sessions = data["sessions"]
        row = sessions[6]
        for key in ("calendar_known_at", "calendar_received_at", "calendar_expires_at"):
            del row[key]
        expected = forecast_calendar(_view(data, 0))
        expected_step = _step(data, 0, [1])
        self.assertEqual(expected_step["state"], "wait_for_decision")
        cutoff = datetime.fromisoformat(sessions[0]["decision"]).astimezone(UTC)
        late = cutoff.isoformat(timespec="microseconds")[:-6] + "001Z"
        row.update(calendar_received_at=late, calendar_known_at=sessions[1]["open"],
                   calendar_expires_at=sessions[6]["decision"])
        self.assertEqual(forecast_calendar(_view(data, 0)), expected)
        self.assertEqual(_step(data, 0, [1]), expected_step)
        # A document is visible but the review itself has not arrived.
        row["calendar_received_at"] = cutoff.isoformat()
        self.assertEqual(_step(data, 0, [1])["state"], "calendar_unavailable")
        pending = forecast_calendar(_view(data, 0))
        self.assertEqual(pending["first_review_gap"]["reason"], "not_yet_known")
        row["calendar_expires_at"] = sessions[-1]["decision"]
        self.assertEqual(forecast_calendar(_view(data, 0)), pending)
        self.assertEqual(_step(data, 0, [1])["state"], "calendar_unavailable")
        self.assertEqual(_step(data, 1, [1])["state"], "snapshot_required")

    def test_exact_counts_across_short_and_long_horizons_preserve_raw_capacity(self):
        for venue in _VENUES:
            data = _reviewed(*venue, count=102)
            sessions = data["sessions"]
            sessions[7]["calendar_expires_at"] = sessions[7]["open"]
            report = forecast_calendar(_view(data, 1))
            self.assertEqual(report["reviewed_sessions"], 5)
            self.assertEqual(report["supplied_sessions"], 100)
            self.assertFalse(report["verified_calendar"] or report["trading_authority"])
            for name, length in (("direction", 5), ("swing", 15), ("positional", 90)):
                with self.subTest(venue=venue[0], horizon=name):
                    section = report["horizons"][name]
                    windows = section["reviewed_windows"]
                    # Signal 7 and any response through session 7 are unusable.
                    eligible = [i for i in range(1, 102 - length) if not i <= 7 <= i + length]
                    self.assertEqual(windows["count"], len(eligible))
                    self.assertIs(windows["from_current_signal"], 1 in eligible)
                    self.assertEqual(section["terminal_date"], sessions[1 + length]["date"])
                    for key, i in (("first", eligible[0]), ("last", eligible[-1])):
                        window = windows[key]
                        self.assertEqual(window["signal_date"], sessions[i]["date"])
                        self.assertEqual(window["entry_date"], sessions[i + 1]["date"])
                        self.assertEqual(window["terminal_date"], sessions[i + length]["date"])
                        self.assertEqual(window["open_local"], sessions[i + 1]["open"])
                        opening = datetime.fromisoformat(sessions[i + 1]["open"]).astimezone(UTC)
                        self.assertEqual(window["open_utc"], opening.isoformat())
                        self.assertEqual(window["complete_before_utc"], (opening - timedelta(seconds=30)).isoformat())
                        self.assertLess(window["decision_utc"], window["complete_before_utc"])
            json.dumps(report, allow_nan=False)

    def test_no_review_is_not_a_verified_start_or_a_ban_on_the_legacy_schedule(self):
        data = fixture(count=7)
        self.assertEqual(_windows(data), {"count": 0, "first": None, "last": None, "from_current_signal": False})
        self.assertEqual(_step(data, 0, [0])["state"], "snapshot_required")
        data = _reviewed(count=6)
        first = data["sessions"][0]
        first["calendar_known_at"] = first["decision"]
        self.assertTrue(_windows(data)["from_current_signal"])
        for key in ("calendar_received_at", "calendar_known_at", "calendar_expires_at"):
            del first[key]
        result = forecast_calendar(_view(data, 0))
        self.assertEqual(result["horizons"]["direction"]["review"], "current")
        self.assertEqual(result["horizons"]["direction"]["reviewed_windows"]["count"], 0)

    def test_strict_buffer_excludes_only_the_impossible_pair_without_shifting_today(self):
        data = _reviewed("XLON", "Europe/London", "GBP", count=9)
        first, second = data["sessions"][:2]
        first["decision"] = first["date"] + "T23:59:50Z"
        second["open"] = second["date"] + "T00:00:20Z"
        blocked = forecast_calendar(_view(data, 0))
        self.assertEqual(blocked["entry"]["date"], second["date"])
        windows = blocked["horizons"]["direction"]["reviewed_windows"]
        self.assertFalse(windows["from_current_signal"])
        self.assertEqual(windows["first"]["signal_date"], second["date"])
        self.assertEqual(windows["count"], 3)
        second["open"] = second["date"] + "T00:00:20.000001Z"
        allowed = _windows(data)
        self.assertEqual(allowed["count"], 4)
        self.assertTrue(allowed["from_current_signal"])
        self.assertEqual(allowed["first"]["open_utc"], second["open"].replace("Z", "+00:00"))

    def test_supplied_exceptional_open_and_early_close_are_real_sessions(self):
        data = _reviewed("NSE", "Asia/Kolkata", "INR", count=9)
        # Shift the entire first session one day earlier and put the Sunday
        # exceptional session back as the first eligible opening.
        sunday = data["sessions"][0]
        saturday = {k: v.replace("2025-01-05", "2025-01-04") for k, v in sunday.items()}
        data["sessions"].insert(0, saturday)
        for s in data["sessions"]:
            s.update(calendar_received_at=saturday["open"], calendar_known_at=saturday["open"])
        sunday["open"] = "2025-01-05T10:30:00+05:30"
        windows = _windows(data)
        self.assertEqual(windows["first"]["open_local"], sunday["open"])
        self.assertEqual(windows["first"]["entry_date"], "2025-01-05")
        self.assertEqual(windows["first"]["terminal_date"], data["sessions"][5]["date"])

    def test_bound_calendar_respects_fixed_cadence_and_plan_horizon(self):
        data = _reviewed(count=126)
        sessions = data["sessions"]
        plan = {"first_signal": sessions[3]["date"], "last_exit": sessions[18]["date"], "cadence": 5, "windows": 3}
        direction = _windows(data, index=4, plan=plan)
        self.assertFalse(direction["from_current_signal"])
        self.assertEqual(direction["count"], 2)
        self.assertEqual(direction["first"]["signal_date"], sessions[8]["date"])
        self.assertEqual(direction["last"]["terminal_date"], sessions[18]["date"])
        self.assertEqual(_windows(data, index=3, name="swing", plan=plan)["count"], 0)
        plan.update(horizon_policy="example", horizon_calendar={"through": sessions[98]["date"]})
        self.assertEqual(_windows(data, index=3, name="swing", plan=plan)["count"], 3)
        positional = _windows(data, index=3, name="positional", plan=plan)
        self.assertEqual(positional["count"], 2)
        self.assertEqual(positional["last"]["terminal_date"], sessions[98]["date"])
        self.assertEqual(_windows(data, index=14, plan=plan)["count"], 0)

    def test_local_and_utc_openings_across_clock_changes_share_the_same_deadline(self):
        for venue, friday, local, utc in (
            (_VENUES[0], "2025-03-07", "2025-03-10T09:00:00-04:00", "2025-03-10T12:59:30+00:00"),
            (_VENUES[1], "2025-03-28", "2025-03-31T09:00:00+01:00", "2025-03-31T07:59:30+00:00"),
        ):
            data = _reviewed(*venue, count=100)
            sessions = data["sessions"]
            index = [s["date"] for s in sessions].index(friday)
            before = forecast_calendar(_view(data, index))
            entry = before["horizons"]["direction"]["reviewed_windows"]["first"]
            self.assertEqual(entry["open_local"], local)
            self.assertEqual(entry["complete_before_utc"], utc)
            self.assertEqual(_step(data, index, [index])["complete_before_utc"], utc)
            monday = sessions[index + 1]
            monday["open"] = entry["open_utc"].replace("+00:00", ".000000000Z")
            self.assertEqual(forecast_calendar(_view(data, index)), before)
            for invalid in (local[:-6] + ".0000001" + local[-6:], local[:-6] + "+00:60"):
                monday["open"] = invalid
                with self.assertRaises(ValueError):
                    _view(data, index)

    def test_incomplete_schedule_never_proposes_a_window_it_cannot_cover(self):
        data = _reviewed(count=5)
        step = _step(data, 0, [0])
        self.assertEqual(step["state"], "calendar_unavailable")
        self.assertEqual(_windows(data)["count"], 0)
