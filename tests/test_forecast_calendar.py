"""Future openings are supplied by the venue. An expired signal cannot roll forward."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizons import fictional_models
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.snapshot import _record
from tests import test_forecasts
from tests.test_evidence import fixture


def market(data, index=253):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), None).market(selector="full")


class ForecastCalendarTests(unittest.TestCase):
    def case(self, venue="XLON", zone="Europe/London", currency="GBP", cadence=1):
        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.prepare(venue, zone, currency, cadence=cadence)
        return case

    def test_supply_and_later_five_session_followup_are_independent(self):
        from stock_pick_lab.forecast_calendar import forecast_calendar

        for remaining in (0, 4, 5, 14, 15, 19, 20, 89, 90, 94, 95, 104):
            with self.subTest(remaining=remaining):
                data = fixture(count=254 + remaining)
                result = forecast_calendar(market(data))
                self.assertEqual(result["supplied_sessions"], remaining)
                self.assertEqual(result["reviewed_sessions"], 0)
                self.assertEqual(result["entry"] is None, remaining == 0)
                for name, n in (("direction", 5), ("swing", 15), ("positional", 90)):
                    item = result["horizons"][name]
                    self.assertEqual(item["missing_sessions"], max(n - remaining, 0))
                    self.assertEqual(item["missing_with_followup"], max(n + 5 - remaining, 0))
                    last_possible = datetime.fromisoformat(data["sessions"][-n]["open"]) - timedelta(seconds=30)
                    self.assertEqual(item["last_supplied_deadline_utc"], last_possible.astimezone(UTC).isoformat())
                    self.assertEqual(item["review"], "short" if remaining < n else "unknown")
                    self.assertEqual(item["terminal_date"], data["sessions"][253 + n]["date"]
                                     if remaining >= n else None)
                    self.assertIsNone(item["registered"])
                    if remaining < n:
                        self.assertIsNone(item["last_deadline_utc"])
                    else:
                        last = datetime.fromisoformat(data["sessions"][-n]["open"]) - timedelta(seconds=30)
                        self.assertEqual(item["last_deadline_utc"], last.astimezone(UTC).isoformat())
                self.assertFalse(result["verified_calendar"] or result["trading_authority"])

    def test_known_review_is_distinct_from_length_and_hidden_corrections(self):
        from stock_pick_lab.forecast_calendar import forecast_calendar

        data = fixture(count=350)
        sessions = data["sessions"]
        for s in sessions[254:]:
            s.update(calendar_known_at=sessions[250]["decision"], calendar_expires_at=sessions[-1]["decision"])
        result = forecast_calendar(market(data))
        self.assertEqual(result["reviewed_sessions"], 95)
        for item in result["horizons"].values():
            self.assertEqual(item["review"], "current")
        sessions[259]["calendar_expires_at"] = sessions[259]["decision"]
        expired = forecast_calendar(market(data))
        self.assertEqual(expired["reviewed_sessions"], 5)
        self.assertEqual(expired["horizons"]["direction"]["review"], "current")
        self.assertEqual(expired["horizons"]["swing"]["review"], "unavailable")
        self.assertEqual(expired["first_review_gap"]["date"], sessions[259]["date"])
        sessions[259]["calendar_known_at"] = sessions[254]["close"]
        sessions[259]["calendar_received_at"] = sessions[253]["decision"]
        pending = forecast_calendar(market(data))
        sessions[259]["calendar_expires_at"] = sessions[-1]["close"]
        data["bars"][-1]["volume"] = 77
        self.assertEqual(pending, forecast_calendar(market(data)))
        self.assertEqual(pending["first_review_gap"]["reason"], "not_yet_known")
        self.assertNotEqual(pending["calendar_digest"], expired["calendar_digest"])

    def test_hidden_review_and_price_cannot_change_an_earlier_timetable(self):
        from stock_pick_lab.forecast_calendar import forecast_calendar

        data = fixture(count=265)
        initial = forecast_calendar(market(data))
        sessions = data["sessions"]
        sessions[254].update(calendar_received_at=sessions[254]["open"],
                             calendar_known_at=sessions[254]["close"],
                             calendar_expires_at=sessions[-1]["decision"])
        data["bars"][-1]["volume"] += 10
        self.assertEqual(forecast_calendar(market(data)), initial)

    def test_unusable_calendar_does_not_invite_recording(self):
        case = self.case()
        for position in (253, 254, 258):
            with self.subTest(position=position):
                sessions = case.data["sessions"]
                sessions[position].update(calendar_known_at=sessions[253]["open"],
                                          calendar_expires_at=sessions[position]["decision"])
                current = market(case.data)
                with patch.object(forecasts, "_now", return_value=current.evidence.cutoff):
                    report = forecasts.forecast_status(current, case.book, case.study_id)
                    self.assertEqual(report["recording"]["state"], "calendar_unavailable")
                    if position != 253:
                        inputs = case.inputs(253)
                        check = forecasts.forecast_status(current, case.book, case.study_id,
                                                          snapshot=inputs[0], forecasts=inputs[1])["preflight"]
                        self.assertFalse(check["ready"])
                        self.assertIn("calendar_unavailable", check["blocked_by"])
                        with self.assertRaisesRegex(ValueError, "calendar"):
                            forecasts.reserve_forecast(current, case.book, case.study_id, *inputs)
                del sessions[position]["calendar_known_at"], sessions[position]["calendar_expires_at"]
                self.assertFalse(list(case.book.glob("*.reservation.json")))

    def test_loaded_book_cannot_supply_a_stale_entry_clock(self):
        case = self.case()
        history = load_forecast_history(case.view(253), case.book, case.study_id)
        session = case.data["sessions"][254]
        session["open"] = (datetime.fromisoformat(session["open"]) + timedelta(hours=1)).isoformat()
        revised = market(case.data)
        self.assertEqual(revised.evidence.input_id, case.view(253).evidence.input_id)
        with self.assertRaisesRegex(ValueError, "calendar"):
            pick_stocks(revised, history=history)

    def test_only_changes_visible_when_reserved_can_invalidate_the_saved_window(self):
        case = self.case()
        case.reserve(253)
        sessions = case.data["sessions"]
        sessions[254].update(calendar_received_at=sessions[254]["open"],
                             calendar_known_at=sessions[254]["close"],
                             calendar_expires_at=sessions[259]["decision"])
        load_forecast_history(market(case.data, 259), case.book, case.study_id)
        sessions[254].update(calendar_received_at=sessions[253]["open"],
                             calendar_known_at=sessions[253]["close"])
        for expiry in (254, 259):
            with self.subTest(expiry=expiry):
                sessions[254]["calendar_expires_at"] = sessions[expiry]["decision"]
                with self.assertRaises(ValueError):
                    load_forecast_history(market(case.data, 259), case.book, case.study_id)
                with self.assertRaises(ValueError):
                    forecasts.review_forecasts(market(case.data, 259), case.book, case.study_id)
                with self.assertRaises(ValueError):
                    forecasts.reserve_forecast(market(case.data), case.book, case.study_id, *case.inputs(253))

    def test_skip_windows_that_cannot_finish_after_the_decision(self):
        from stock_pick_lab.forecast_calendar import recording_step

        case = self.case()
        sessions = case.data["sessions"]
        sessions[253]["decision"] = sessions[253]["date"] + "T23:59:55+00:00"
        sessions[254]["open"] = sessions[254]["date"] + "T00:00:11+00:00"
        base = market(case.data, 252)
        dates = {case.days[i]: i for i in (253, 254)}
        step = recording_step(base, case.days, dates, base.evidence.cutoff, False)
        self.assertEqual(step["signal_date"], str(case.days[254]))
        self.assertEqual(step["state"], "wait_for_decision")
        self.assertLess(step["not_before_utc"], step["complete_before_utc"])
        current = market(case.data, 254)
        early = recording_step(current, case.days, dates, base.evidence.cutoff, False)
        self.assertEqual(early["state"], "wait_for_decision")

    def test_preopen_cutoff_and_first_unfinished_session_on_four_venues(self):
        for args in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                     ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            case = self.case(*args)
            first = case.market.evidence._source.calendar[case.days[254]]
            boundary = first.opening - timedelta(seconds=30)
            for clock, expected in ((boundary - timedelta(microseconds=1), "snapshot_required"),
                                    (boundary, "wait_for_decision"), (first.opening, "wait_for_decision"),
                                    (first.close, "wait_for_decision"), (first.decision, "refresh_evidence")):
                with self.subTest(venue=args[0], clock=clock), patch.object(forecasts, "_now", return_value=clock):
                    report = forecasts.forecast_status(case.view(253), case.book, case.study_id)
                    entry = report["calendar"]["entry"]
                    self.assertEqual(entry["date"], str(case.days[254]))
                    self.assertEqual(entry["complete_before_utc"], boundary.isoformat())
                    next_step = report["recording"]
                    self.assertEqual(next_step["state"], expected)
                    retry = clock >= boundary
                    self.assertEqual(next_step["signal_date"], str(case.days[254 if retry else 253]))
                    if retry:
                        self.assertEqual(next_step["not_before_utc"], first.decision.isoformat())
                        self.assertEqual(report["current"]["state"], "missed")
                        with self.assertRaises(ValueError):
                            forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *case.inputs(253))
            self.assertFalse(list(case.book.glob("*.reservation.json")))

    def test_last_preopen_capture_and_five_session_cadence(self):
        case = self.case(cadence=5)
        view = case.view(253)
        calendar = view.evidence._source.calendar
        stamp = calendar[case.days[254]].opening - timedelta(seconds=30, microseconds=1)
        snapshot, request = case.inputs(253)
        original = _record(view, view.as_of, stamp.isoformat(), 3, 5, None, economic=True)
        snapshot.write_text(json.dumps(original))
        request.write_text(json.dumps({**json.loads(request.read_text()), "record_sha256": original["record_sha256"]}))
        with patch.object(forecasts, "_now", return_value=stamp):
            result = forecasts.reserve_forecast(view, case.book, case.study_id, snapshot, request)
            self.assertFalse(result["reused"])
        with patch.object(forecasts, "_now", return_value=calendar[case.days[257]].decision):
            status = forecasts.forecast_status(view, case.book, case.study_id)
            self.assertEqual(status["current"]["state"], "recorded")
            self.assertEqual(status["recording"]["state"], "wait_for_decision")
            self.assertEqual(status["recording"]["signal_date"], str(case.days[258]))
            self.assertEqual(status["recording"]["entry_date"], str(case.days[259]))

    def test_closure_across_daylight_saving_uses_the_next_supplied_open(self):
        from stock_pick_lab.forecast_calendar import forecast_calendar

        data = fixture()
        days = [s["date"] for s in data["sessions"]]
        data["sessions"].pop(days.index("2025-03-10"))
        data["bars"] = [row for row in data["bars"] if row["date"] != "2025-03-10"]
        result = forecast_calendar(market(data, days.index("2025-03-07")))
        self.assertEqual(result["decision_utc"], "2025-03-07T21:05:00+00:00")
        self.assertEqual(result["entry"]["open_local"], "2025-03-11T09:00:00-04:00")
        self.assertEqual(result["entry"]["complete_before_utc"], "2025-03-11T12:59:30+00:00")

    def test_expired_assembly_does_not_create_an_orphan_record(self):
        case = self.case()
        begin = case.market.at(253).cutoff
        inputs = case.inputs(253)
        for final in (begin + timedelta(seconds=301), begin - timedelta(microseconds=1)):
            with (patch.object(forecasts, "_now", side_effect=[begin, final]), self.assertRaises(ValueError)):
                forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *inputs)
            self.assertEqual([p.name for p in case.book.iterdir()], ["plan.study.json"])

    def test_registration_span_cannot_be_extended_in_a_live_agent(self):
        case = self.case()
        models = case.root / "profiles.json"
        models.write_text(json.dumps(fictional_models(case.base.as_of)))
        book = case.root / "horizons"
        study = forecasts.prepare_forecasts(case.base, book, 2, case.model_id, case.days[249], .46,
                                            horizon_models=models)["study_id"]
        case.evidence.write_text(json.dumps(fixture("XLON", "Europe/London", "GBP", count=354)))
        current = load_evidence(case.evidence, case.days[253]).market(selector="full")
        report = forecasts.forecast_status(current, book, study)
        capacity = report["calendar"]
        self.assertEqual(capacity["supplied_sessions"], 100)
        self.assertEqual(capacity["registered_sessions"], 10)
        self.assertTrue(capacity["horizons"]["direction"]["registered"])
        for name in ("swing", "positional"):
            self.assertFalse(capacity["horizons"][name]["registered"])
            self.assertEqual(capacity["horizons"][name]["missing_sessions"], 0)
        history = load_forecast_history(current, book, study)
        response = pick_stocks(current, history=history)
        self.assertEqual(response["forecast_calendar"], capacity)
        response["forecast_calendar"]["entry"].clear()
        self.assertEqual(pick_stocks(current, history=history)["forecast_calendar"], capacity)
        self.assertEqual(report["recording"]["state"], "schedule_exhausted")

    def test_cli_uses_venue_local_open(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.json"
            data = fixture("XTKS", "Asia/Tokyo", "JPY", count=350)
            path.write_text(json.dumps(data))
            args = parser().parse_args(["forecast-calendar", "--evidence", str(path),
                                        "--as-of", data["sessions"][253]["date"]])
            session = data["sessions"][254]
            result = run(args)
            self.assertEqual(result["entry"]["date"], session["date"])
            self.assertEqual(result["entry"]["open_local"], session["open"])
            self.assertEqual(result["timezone"], "Asia/Tokyo")
            self.assertEqual(result, run(args))
