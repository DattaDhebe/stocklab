"""Calendar space after a terminal does not imply time to record at that terminal."""

import unittest
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from stock_pick_lab.forecast_calendar import forecast_calendar
from stock_pick_lab.forecast_capacity import forecast_capacity
from tests.test_calendar_boundaries import _reviewed, _step, _view


def _gap(data, terminal, microseconds=0):
    zone = ZoneInfo(data["timezone"])
    signal, entry = data["sessions"][terminal:terminal + 2]
    decision = datetime.fromisoformat(signal["date"] + "T23:59:50").replace(tzinfo=zone)
    opening = decision + timedelta(seconds=30, microseconds=microseconds)
    assert str(opening.date()) == entry["date"]
    signal["decision"] = decision.isoformat()
    entry["open"] = opening.isoformat()
    return decision.astimezone(UTC), opening.astimezone(UTC)


class FollowupTimingTests(unittest.TestCase):
    def test_terminal_decision_requires_strict_room_before_the_next_deadline(self):
        for name, length in (("direction", 5), ("swing", 15), ("positional", 90)):
            for tick in (-1, 0, 1):
                with self.subTest(name=name, tick=tick):
                    data = _reviewed("XTKS", "Asia/Tokyo", "JPY", count=length + 7)
                    decision, opening = _gap(data, 1 + length, tick)
                    # The calendar starts on the chosen signal. Proposed capacity
                    # starts one session after the decision used to plan the study.
                    horizon = forecast_calendar(_view(data, 1))["horizons"][name]
                    self.assertEqual(horizon["missing_with_followup"], 0)
                    self.assertTrue(horizon["reviewed_windows"]["from_current_signal"])
                    timing = horizon["followup"]
                    self.assertEqual(timing["decision_utc"], decision.isoformat())
                    self.assertEqual(timing["next_open_utc"], opening.isoformat())
                    self.assertEqual(timing["complete_before_utc"], (opening - timedelta(seconds=30)).isoformat())
                    self.assertIs(timing["time_available"], tick > 0)
                    step = _step(data, 0, [1 + length])
                    self.assertEqual(step["state"], "wait_for_decision" if tick > 0 else "schedule_exhausted")
                    report = forecast_capacity(_view(data, 0), windows=1)["horizons"][name]
                    self.assertEqual((report["with_terminal"], report["with_followup"]), (1, 1))
                    self.assertEqual(report["with_followup_time"], int(tick > 0))
                    self.assertEqual(report["followup_too_late"], int(tick <= 0))

    def test_partial_extension_shows_first_open_without_counting_an_entire_followup(self):
        # The original plan ends at the terminal. Supplied dates may help a
        # separate study but cannot enlarge that registration.
        data = _reviewed(count=12)
        days = data["sessions"]
        plan = {"first_signal": days[1]["date"], "last_exit": days[6]["date"], "cadence": 5, "windows": 1}
        for count in (7, 8, 11, 12):
            with self.subTest(count=count):
                source = _reviewed(count=count)
                info = forecast_calendar(_view(source, 1), plan=plan)
                self.assertEqual(info["registered_sessions"], 5)
                self.assertTrue(info["horizons"]["direction"]["registered"])
                self.assertIsNone(info["horizons"]["swing"]["followup"])
                horizon = info["horizons"]["direction"]
                self.assertEqual(horizon["missing_with_followup"], 12 - count)
                timing = horizon["followup"]
                self.assertIsNotNone(timing["decision_utc"])
                self.assertIs(timing["time_available"], True if count >= 8 else None)
                for field in ("next_open_utc", "complete_before_utc"):
                    self.assertEqual(timing[field] is None, count == 7)
                item = forecast_capacity(_view(source, 0), windows=1)["horizons"]["direction"]
                self.assertEqual(item["with_followup"], int(count == 12))
                self.assertEqual(item["with_followup_time"], item["with_followup"])
                self.assertEqual(item["followup_too_late"], 0)

    def test_extra_time_does_not_claim_an_expired_review_permits_recording(self):
        data = _reviewed(count=12)
        entry = data["sessions"][7]
        entry["calendar_expires_at"] = entry["open"]
        horizon = forecast_calendar(_view(data, 1))["horizons"]["direction"]
        self.assertIs(horizon["followup"]["time_available"], True)
        self.assertEqual(_step(data, 0, [6])["state"], "calendar_unavailable")
        item = forecast_capacity(_view(data, 0), windows=1)["horizons"]["direction"]
        self.assertEqual((item["with_followup_time"], item["followup_too_late"]), (1, 0))

    def test_only_full_retained_spans_count_and_a_later_open_cannot_repair_a_tie(self):
        data = _reviewed("XLON", "Europe/London", "GBP", count=13)
        _gap(data, 6)
        for retained, timed, late in ((10, 0, 0), (11, 0, 1), (12, 1, 1)):
            with self.subTest(retained=retained):
                report = forecast_capacity(_view(data, 0), windows=2, cadence=1, source_bytes=1000,
                                           source_free_bytes=1000 * retained)
                self.assertEqual(report["schedule"]["additional"], 2)
                item = report["horizons"]["direction"]
                self.assertEqual(item["with_terminal"], 2)
                self.assertEqual(item["with_followup"], timed + late)
                self.assertEqual(item["with_followup_time"], timed)
                self.assertEqual(item["followup_too_late"], late)

    def test_after_missing_the_open_original_horizons_move_to_the_next_signal_only(self):
        from unittest.mock import patch

        from stock_pick_lab import forecasts
        from tests import test_horizon_scope
        from tests.test_funding import fixture, market_for

        suite = test_horizon_scope.HorizonScopeTests()
        self.addCleanup(suite.doCleanups)
        # The plan froze 15 sessions after the first signal and ten after the second.
        case = suite.study(268)
        case.market = market_for(fixture(count=355))
        current = case.view(253)
        days = case.market.sessions
        deadline = forecasts._cutoff(current, days, 253)
        with patch.object(forecasts, "_now", return_value=deadline - timedelta(microseconds=1)):
            before = forecasts.forecast_status(current, case.book, case.study_id)
        first = before["recording_windows"]
        self.assertEqual(first["signal_date"], str(days[253]))
        swing = first["horizons"]["swing"]
        self.assertEqual((swing["missing_registered"], swing["terminal_date"]), (0, str(days[268])))
        self.assertEqual(swing["missing_with_followup"], 0)
        self.assertIs(swing["followup"]["time_available"], True)

        with patch.object(forecasts, "_now", return_value=deadline):
            after = forecasts.forecast_status(current, case.book, case.study_id)
        self.assertEqual(after["calendar"], before["calendar"])
        second = after["recording_windows"]
        self.assertEqual(second["signal_date"], str(days[258]))
        self.assertEqual(second["entry_date"], str(days[259]))
        for name, short in (("swing", 5), ("positional", 80)):
            item = second["horizons"][name]
            self.assertTrue(item["enabled"])
            self.assertEqual(item["missing_registered"], short)
            for key in ("terminal_date", "missing_with_followup", "followup"):
                self.assertIsNone(item[key])
        with patch.object(forecasts, "_now", return_value=forecasts._cutoff(current, days, 258)):
            last = forecasts.forecast_status(current, case.book, case.study_id)
        self.assertEqual(last["recording"]["state"], "schedule_exhausted")
        self.assertIsNone(last["recording_windows"])

    def test_direction_only_book_does_not_imply_long_horizons(self):
        from unittest.mock import patch

        from stock_pick_lab import forecasts
        from tests import test_forecasts

        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch.object(forecasts, "_now", return_value=case.view(253).evidence.cutoff):
            result = forecasts.forecast_status(case.view(253), case.book, case.study_id)
        rows = result["recording_windows"]["horizons"]
        self.assertEqual(rows["direction"]["missing_registered"], 0)
        for name in ("swing", "positional"):
            self.assertFalse(rows[name]["enabled"])
            self.assertIsNone(rows[name]["missing_registered"])
            self.assertIsNone(rows[name]["followup"])
