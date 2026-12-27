"""A trading session, a local review date and the receipt clock are separate boundaries."""

import json
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from stock_pick_lab.archive import review_archive
from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import capture, evaluate
from tests.test_evidence import fixture


def holiday(data, day):
    return {**data, **{key: [r for r in data[key] if r["date"] != str(day)] for key in ("sessions", "bars")}}


class CutoffHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_holiday_review_must_reach_local_midnight_and_keeps_friday_decision(self):
        for exchange, zone, currency in (("XNAS", "America/New_York", "USD"), ("XTKS", "Asia/Tokyo", "JPY")):
            data = fixture(exchange, zone, currency, count=212)
            signal, close, monday = [date.fromisoformat(data["sessions"][i]["date"]) for i in (200, 205, 206)]
            source = _Manifest(holiday(data, monday))
            original = Evidence(source, signal, None)
            review = Evidence(source, monday, None).market()
            midnight = datetime.combine(monday, time(), ZoneInfo(zone)).astimezone(UTC)
            path = self.root / f"{exchange}.snapshot.json"
            with self.subTest(exchange=exchange), patch("stock_pick_lab.snapshot.datetime") as clock:
                clock.now.return_value = original.cutoff
                capture(original.market(), path, economic=True)
                clock.now.return_value = midnight - timedelta(microseconds=1)
                with self.assertRaisesRegex(ValueError, "valuation"):
                    evaluate(review, path)
                for scheduled in (False, True):
                    with self.assertRaisesRegex(ValueError, "valuation"):
                        review_archive(review, [path], scheduled=scheduled)
                clock.now.return_value = midnight
                result = evaluate(review, path)
                self.assertEqual(result["context"]["as_of"], str(monday))
                self.assertEqual(result["context"]["cutoff"], source.calendar[close].decision.isoformat())
                self.assertEqual(result["last_session"], str(close))
                audit = review_archive(review, [path], scheduled=True)
                self.assertEqual(audit["schedule_comparison"]["last_window_end"], str(close))
                with self.assertRaisesRegex(ValueError, "session"):
                    capture(review, self.root / "holiday.snapshot.json", economic=True)

    def test_a_delayed_friday_correction_never_becomes_a_monday_session(self):
        data = fixture(count=222)
        signal, monday, tuesday = [date.fromisoformat(data["sessions"][i]["date"]) for i in (215, 216, 217)]
        data = holiday(data, monday)
        base = self.root / "base.json"
        batch = self.root / "batch.json"
        output = self.root / "combined.json"
        snapshot = self.root / "friday.snapshot.json"
        prefix = {**data, **{key: [r for r in data[key] if r["date"] <= str(signal)] for key in ("sessions", "bars")}}
        base.write_text(json.dumps(prefix), encoding="utf-8")
        friday = load_evidence(base, signal)
        request = capture(friday.market(), snapshot, economic=True)
        bar = next(r for r in data["bars"] if r["date"] == str(signal) and r["ticker"] == "XNAS:007.A")
        correction = dict(bar, volume=100, revision=1, received_at=f"{monday}T10:00:00-05:00")
        data["bars"].append(correction)
        batch.write_text(json.dumps(data), encoding="utf-8")
        receipt = extend_evidence(base, batch, output)
        self.assertEqual(receipt["previous_input_id"], request["input_sha256"])
        monday_view = load_evidence(output, monday).market()
        self.assertEqual(monday_view.evidence.cutoff, friday.cutoff)
        self.assertEqual(evaluate(monday_view, snapshot)["sessions_needed"], 5)
        after = load_evidence(output, date.fromisoformat(data["sessions"][-1]["date"])).market()
        report = evaluate(after, snapshot)
        self.assertEqual(report["first_session"], str(tuesday))
        self.assertEqual(report["choices"], request["choices"])
        self.assertEqual(report["selected"], ["XNAS:007.A"])
        self.assertEqual(report["summary"]["completed"], 1)
        self.assertEqual(review_archive(after, [snapshot])["mature_dates"], 1)

    def test_csv_benchmark_only_date_cannot_move_the_next_exchange_open(self):
        data = fixture("NSE", "Asia/Kolkata", "INR", count=207)
        friday, monday, tuesday, end = [date.fromisoformat(data["sessions"][i]["date"]) for i in (200, 201, 202, 206)]
        evidence = Evidence(_Manifest(data), end, None)
        bars = [bar for bar in evidence.raw_bars if bar.date != monday or bar.exchange == "INDEX"]
        for economic in (False, True):
            path = self.root / f"csv-{economic}.snapshot.json"
            saved = capture(Market(bars, friday, evidence.benchmark), path, economic=economic)
            self.assertNotIn("execution_calendar", saved)
            pending = evaluate(Market(bars, monday, evidence.benchmark), path)
            self.assertEqual(pending["sessions_needed"], 5)
            completed = evaluate(Market(bars, end, evidence.benchmark), path)
            self.assertEqual((completed["first_session"], completed["last_session"]), (str(tuesday), str(end)))

    def test_supplied_opening_and_fifth_decision_cannot_move_after_capture(self):
        data = fixture(count=209)
        days = [date.fromisoformat(row["date"]) for row in data["sessions"]]
        original = holiday(data, days[201])
        snapshot = self.root / "closed-monday.json"
        capture(Evidence(_Manifest(original), days[200], None).market(), snapshot, economic=True)
        review = Evidence(_Manifest(original), days[-1], None).market()
        result = evaluate(review, snapshot)
        self.assertEqual((result["first_session"], result["last_session"]), (str(days[202]), str(days[206])))
        for index, field in ((201, None), (202, "open"), (204, "close"), (206, "decision")):
            changed = fixture(count=209)
            if field:
                session = changed["sessions"][index]
                session[field] = (datetime.fromisoformat(session[field]) + timedelta(seconds=1)).isoformat()
                changed = holiday(changed, days[201])
            updated = Evidence(_Manifest(changed), days[-1], None).market()
            with self.subTest(index=index), self.assertRaises(ValueError):
                evaluate(updated, snapshot)
            for scheduled in (False, True):
                with self.subTest(index=index, scheduled=scheduled), self.assertRaises(ValueError):
                    review_archive(updated, [snapshot], scheduled=scheduled)

    def test_partial_calendar_accepts_new_sessions_and_checks_reviews_separately(self):
        data = fixture(count=203)
        signal = date.fromisoformat(data["sessions"][200]["date"])
        snapshot = self.root / "partial.json"
        saved = capture(Evidence(_Manifest(data), signal, None).market(), snapshot, economic=True)
        scope = saved["execution_calendar"]
        self.assertEqual((scope["sessions"], scope["through"]), (2, data["sessions"][-1]["date"]))
        extended = fixture(count=207)
        sessions = extended["sessions"]
        end = date.fromisoformat(sessions[-1]["date"])
        sessions[201].update(calendar_known_at=sessions[201]["open"],
                             calendar_expires_at=sessions[206]["decision"])
        extended["bars"][2 * 201]["volume"] += 10
        sessions[203]["open"] = sessions[203]["open"].replace("09:00:", "09:01:")
        later = Evidence(_Manifest(extended), end, None).market()
        self.assertEqual(evaluate(later, snapshot)["status"], "evaluated")
        self.assertEqual(review_archive(later, [snapshot])["mature_dates"], 1)
        sessions[201]["calendar_expires_at"] = sessions[201]["decision"]
        expired = evaluate(Evidence(_Manifest(extended), end, None).market(), snapshot)
        self.assertEqual(expired["summary"]["unresolved"], 1)
        sessions[201]["open"] = sessions[201]["open"].replace("09:00:", "09:01:")
        with self.assertRaises(ValueError):
            evaluate(Evidence(_Manifest(extended), end, None).market(), snapshot)
        record = json.loads(snapshot.read_bytes())
        del record["execution_calendar"]
        snapshot.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "calendar"):
            evaluate(later, snapshot)
