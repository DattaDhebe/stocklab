"""Fictional annual notices can identify missing dates but never create a session."""

import hashlib
import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab import forecast_calendar as api
from stock_pick_lab.__main__ import parser, run
from tests.test_calendar_inventory import attach
from tests.test_evidence import fixture
from tests.test_forecast_calendar import market


def worksheet(data):
    result = {k: data[k] for k in ("exchange", "timezone", "calendar_id")}
    result.update(
        version=1,
        assembled_at="2025-01-03T12:00:00Z",
        documents=[{"source_id": source, "bytes": 254, "sha256": f"{i+1:064x}",
                    "received_at": "2025-01-03T11:59:59.999999999Z"}
                   for i, source in enumerate(("notice-0", "trade-table"))],
        years=[{"year": 2025, "source_id": "notice-0", "weekdays": [1, 2, 3, 4, 5],
                "closed": ["2025-01-12", "2025-01-13"], "special": ["2025-01-05", "2025-01-18"],
                "hours_pending": []}],
        trade_dates=[{"source_id": "trade-table", "from": "2025-01-13", "through": "2025-01-18",
                      "dates": [f"2025-01-{i}" for i in range(14, 19)]}])
    return result


def hours_sheet(data):
    sheet = worksheet(data)
    sheet["documents"].append(dict(sheet["documents"][0], source_id="session-notice", sha256="c"*64))
    first = data["sessions"][0]

    def notice(day):
        def clock(key, minutes=0):
            return (datetime.fromisoformat(day + first[key][10:]) + timedelta(minutes=minutes)).isoformat()

        return {"date": day, "source_id": "session-notice", "open": clock("open"),
                "closes": {"early": clock("close", -10), "late": clock("close")},
                "history_ready_at": clock("decision")}

    return dict(sheet, version=2, special_hours=[notice(day) for day in sheet["years"][0]["special"]])


class SpecialHoursTests(unittest.TestCase):
    def test_distinct_closes_and_daily_floor_leave_the_original_calendar_intact(self):
        for profile in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                        ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(profile=profile):
                data = fixture(*profile, count=6)
                view = market(data, 1)
                sheet = hours_sheet(data)
                report = api.forecast_calendar(view, worksheet=sheet)
                review = report.pop("worksheet")
                self.assertEqual(report, api.forecast_calendar(view))
                self.assertEqual(review["status"], "review_required")
                self.assertFalse(review["verified_calendar"] or review["trading_authority"])
                self.assertIn("2025-01-18", review["candidate_dates"])
                first, upcoming = review["special_hours"]
                self.assertEqual(upcoming["status"], "outside_calendar")
                self.assertEqual(first["status"], "matched")
                hours = sheet["special_hours"][0]
                self.assertEqual(first["classes"], 2)
                self.assertEqual(first["open_local"], hours["open"])
                self.assertEqual(first["earliest_close_local"], hours["closes"]["early"])
                self.assertEqual(first["latest_close_local"], hours["closes"]["late"])
                self.assertEqual(first["history_ready_local"], hours["history_ready_at"])
                self.assertNotIn("session-notice", json.dumps(review))
                sheet["special_hours"].reverse()
                hours["open"] = datetime.fromisoformat(hours["open"]).astimezone(UTC).isoformat()
                self.assertEqual(review, api.forecast_calendar(view, worksheet=sheet)["worksheet"])
                hours["closes"]["early"] = hours["closes"]["late"]
                changed = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
                self.assertNotEqual(review["digest"], changed["digest"])

    def test_earliest_close_cannot_cover_later_class_or_early_daily_decision(self):
        data = fixture(count=6)
        view = market(data, 1)
        for field in ("open", "closes", "history_ready_at"):
            sheet = hours_sheet(data)
            row = sheet["special_hours"][0]
            if field == "closes":
                row[field]["late"] = row[field]["early"]
            else:
                row[field] = (datetime.fromisoformat(row[field]) + timedelta(microseconds=1)).isoformat()
            result = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
            self.assertEqual(result["status"], "conflict")
            self.assertEqual(result["special_hours"][0]["status"], "schedule_mismatch")
            self.assertEqual(result["unresolved_dates"], [row["date"]])
            self.assertFalse(result["candidate_dates"])
        sheet = hours_sheet(data)
        row = sheet["special_hours"][0]
        row["history_ready_at"] = "2025-01-05T13:00:00-05:00"
        data["sessions"][0]["history_ready_at"] = row["history_ready_at"]
        self.assertEqual(api.forecast_calendar(market(data, 1), worksheet=sheet)["worksheet"]["status"],
                         "review_required")
        row["history_ready_at"] = data["sessions"][0]["decision"]
        self.assertEqual(api.forecast_calendar(market(data, 1), worksheet=sheet)["worksheet"]["status"], "conflict")

    def test_unconfirmed_hours_stop_at_the_gap_even_with_trade_date_evidence(self):
        data = fixture(count=6)
        view = market(data, 1)
        sheet = hours_sheet(data)
        extra = sheet["special_hours"].pop()
        report = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
        self.assertEqual(report["special_hours"][1]["status"], "missing")
        self.assertEqual(report["candidate_dates"][-1], "2025-01-17")
        self.assertEqual(report["stopped_at"], extra["date"])
        self.assertNotIn(extra["date"], report["candidates_in_trade_tables"])
        sheet["special_hours"] = [extra]
        report = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
        self.assertEqual(report["status"], "conflict")
        self.assertEqual(report["unresolved_dates"], ["2025-01-05"])
        self.assertFalse(report["candidate_dates"])

    def test_preserve_disagreements_even_when_the_latest_close_matches(self):
        data = fixture(count=6)
        sheet = hours_sheet(data)
        view = market(data, 1)
        row = sheet["special_hours"][0]
        sheet["documents"].append(dict(sheet["documents"][-1], source_id="amendment", sha256="d"*64))
        other = dict(row, source_id="amendment", closes=dict(row["closes"]))
        sheet["special_hours"].append(other)
        self.assertEqual(api.forecast_calendar(view, worksheet=sheet)["worksheet"]["status"], "review_required")
        other["closes"]["early"] = other["closes"]["late"]
        result = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
        self.assertEqual(result["special_hours"][0], {"date": row["date"], "status": "disputed"})
        self.assertFalse(result["candidate_dates"])
        sheet["special_hours"].reverse()
        self.assertEqual(result, api.forecast_calendar(view, worksheet=sheet)["worksheet"])

    def test_require_unambiguous_citations_and_local_clocks(self):
        data = fixture(count=6)
        view = market(data, 1)
        for change in (
            lambda s, r: s.update(version=1), lambda s, r: s.pop("special_hours"),
            lambda s, r: s["documents"][-1].update(received_at="2025-01-03T12:00:00.000000001Z"),
            lambda s, r: s["documents"][-1].update(sha256=s["documents"][0]["sha256"]),
            lambda s, r: s["special_hours"].append(r), lambda s, r: r.update(date="2025-01-06"),
            lambda s, r: r.update(source_id="notice-0"), lambda s, r: r.update(source_id="absent"),
            lambda s, r: r.update(open="2025-01-05T09:00:00-04:00"),
            lambda s, r: r.update(open="2025-01-05T04:59:59Z"),
            lambda s, r: r.update(history_ready_at="2025-01-06T05:00:00Z"),
            lambda s, r: r.update(history_ready_at=r["closes"]["early"]),
            lambda s, r: r.update(closes={}), lambda s, r: r.update(closes={"standard": r["open"]}),
            lambda s, r: r.update(closes={"regular": "2025-01-05T11:15:00-04:00"}),
            lambda s, r: r.update(closes={"invalid group": r["history_ready_at"]}),
            lambda s, r: r.update(open="2025-01-05T09:00:00.0000001-05:00"),
            lambda s, r: r.update(auction="2025-01-05T10:00:00-05:00"),
        ):
            sheet = hours_sheet(data)
            change(sheet, sheet["special_hours"][0])
            with self.subTest(change=change), self.assertRaises(ValueError):
                api.forecast_calendar(view, worksheet=sheet)


class WorksheetTests(unittest.TestCase):
    def test_japan_demo_cli_checks_trade_dates_without_moving_registration_limits(self):
        years = [{"source_id": "annual", "year": year, "weekdays": [1, 2, 3, 4, 5],
                  "closed": closed, "hours_pending": [], "special": []}
                 for year, closed in ((2025, []), (2026, ["2026-01-01"]))]
        trades = [{"source_id": "january", "from": "2026-01-01", "through": "2026-01-06",
                   "dates": ["2026-01-02", "2026-01-05", "2026-01-06"]}]
        documents = []
        for name, rows in (("annual", years), ("january", trades)):
            raw = json.dumps(rows, sort_keys=True).encode()
            documents.append({"source_id": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                              "received_at": "2025-12-22T02:00:00Z"})
        sheet = {"version": 1, "exchange": "XTKS", "timezone": "Asia/Tokyo", "calendar_id": "fictional-weekdays-v1",
                 "assembled_at": "2025-12-23T04:00:00Z", "documents": documents, "years": years, "trade_dates": trades}
        with TemporaryDirectory() as folder:
            evidence, path = (Path(folder) / name for name in ("sessions.json", "demo.worksheet.json"))
            path.write_text(json.dumps(sheet))
            cli = parser()
            run(cli.parse_args(["demo", "--format", "evidence", "--market", "japan", "--output", str(evidence)]))
            args = ["forecast-calendar", "--evidence", str(evidence), "--as-of", "2025-12-24"]
            original = run(cli.parse_args(args))
            check = cli.parse_args([*args, "--worksheet", str(path)])
            report = run(check)
            review = report.pop("worksheet")
            self.assertEqual(original, report)
            self.assertEqual(report["supplied_sessions"], 5)
            self.assertEqual(review["status"], "review_required")
            self.assertEqual(review["years"][0]["matched_sessions"], 261)
            self.assertEqual(review["candidates_in_trade_tables"], trades[0]["dates"])
            self.assertEqual(review["horizons"]["swing"],
                             {"missing_sessions": 10, "last_candidate": "2026-01-15",
                              "last_with_followup": "2026-01-22"})
            path.write_text("null")
            with self.assertRaises(ValueError):
                run(check)

    def test_spot_future_dates_without_changing_any_opening_or_review(self):
        for venue, zone, currency in (
            ("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
            ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR"),
        ):
            with self.subTest(venue=venue):
                data = fixture(venue, zone, currency, count=6)
                view = market(data, 1)
                base = api.forecast_calendar(view)
                report = api.forecast_calendar(view, worksheet=worksheet(data))
                result = report.pop("worksheet")
                self.assertEqual(base, report)
                self.assertEqual(base, api.forecast_calendar(view))
                self.assertTrue(result["planning_only"])
                self.assertFalse(result["verified_calendar"] or result["trading_authority"])
                self.assertEqual(result["status"], "review_required")
                self.assertEqual(result["years"][0]["matched_sessions"], 6)
                self.assertEqual(result["trade_dates_checked"], 5)
                self.assertEqual(result["candidate_dates"][:5], [f"2025-01-{i}" for i in range(14, 19)])
                self.assertEqual(len(result["candidate_dates"]), 91)
                for name, missing, last in (("direction", 1, "2025-01-14"), ("swing", 11, "2025-01-27"),
                                            ("positional", 86, result["candidate_dates"][85])):
                    plan = result["horizons"][name]
                    self.assertEqual(plan["missing_sessions"], missing)
                    self.assertEqual(plan["last_candidate"], last)
                    self.assertEqual(plan["last_with_followup"], result["candidate_dates"][missing + 4])
                self.assertNotIn("notice-0", json.dumps(result))

    def test_gaps_and_conflicting_sessions_are_reported_before_extending_the_grid(self):
        data = fixture(count=6)
        day = data["sessions"].pop(2)["date"]
        data["bars"] = [b for b in data["bars"] if b["date"] != day]
        sheet = worksheet(data)
        sheet["years"][0]["closed"].insert(0, "2025-01-08")
        result = api.forecast_calendar(market(data, 1), worksheet=sheet)["worksheet"]
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(result["missing_dates"], ["2025-01-07"])
        self.assertEqual(result["unexpected_sessions"], ["2025-01-08"])
        self.assertFalse(result["candidate_dates"])
        self.assertIsNone(result["horizons"]["direction"]["last_candidate"])

    def test_a_supplied_open_cannot_resolve_an_exception_awaiting_hours(self):
        data = fixture(count=6)
        sheet = worksheet(data)
        sheet["years"][0]["hours_pending"] = [data["sessions"][4]["date"]]
        result = api.forecast_calendar(market(data, 1), worksheet=sheet)["worksheet"]
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(result["unresolved_dates"], ["2025-01-09"])
        self.assertFalse(result["unexpected_sessions"] or result["candidate_dates"])

    def test_show_unchecked_history_and_stop_at_the_first_missing_year(self):
        data = fixture(count=6)
        sheet = worksheet(data)
        sheet["years"][0].update(year=2028, closed=["2028-02-29"], special=[])
        sheet["trade_dates"] = []
        sheet["documents"].pop()
        view = market(data, 1)
        result = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
        self.assertEqual(result["unchecked_years"], [2025])
        self.assertEqual(result["stopped_at"], "2025-01-11")
        self.assertFalse(result["candidate_dates"])
        sheet["years"][0].update(year=2027, closed=["2027-02-29"])
        with self.assertRaises(ValueError):
            api.forecast_calendar(view, worksheet=sheet)

    def test_do_not_roll_over_a_pending_special_or_an_unknown_year(self):
        data = fixture(count=6)
        sheet = worksheet(data)
        sheet["years"][0]["hours_pending"] = ["2025-01-19"]
        view = market(data, 1)
        result = api.forecast_calendar(view, worksheet=sheet)["worksheet"]
        self.assertEqual(result["candidate_dates"][-1], "2025-01-18")
        self.assertEqual(result["stopped_at"], "2025-01-19")
        self.assertIsNone(result["horizons"]["direction"]["last_with_followup"])
        data = fixture(count=256)  # Friday at the end of December
        sheet = worksheet(data)
        sheet["years"][0].update(closed=[], special=["2025-01-05"])
        sheet["documents"].pop()
        sheet["trade_dates"] = []
        result = api.forecast_calendar(market(data, 255), worksheet=sheet)["worksheet"]
        self.assertEqual(result["stopped_at"], "2026-01-01")
        self.assertEqual(result["candidate_dates"][-1], "2025-12-31")
        self.assertIsNone(result["horizons"]["direction"]["last_candidate"])
        sheet["years"].append(dict(sheet["years"][0], year=2026, special=[], weekdays=[1, 2, 3, 4, 7]))
        result = api.forecast_calendar(market(data, 255), worksheet=sheet)["worksheet"]
        self.assertIn("2026-01-04", result["candidate_dates"])
        self.assertNotIn("2026-01-02", result["candidate_dates"])

    def test_repeated_notices_must_agree_and_cannot_replace_the_cited_bytes(self):
        data = fixture(count=6)
        attach(data["sessions"][0])
        sheet = worksheet(data)
        sheet["documents"].append(dict(sheet["documents"][0], source_id="reissue", sha256="b"*64))
        sheet["years"].append(dict(sheet["years"][0], source_id="reissue"))
        view = market(data, 1)

        def run():
            return api.forecast_calendar(view, worksheet=sheet)["worksheet"]

        original = run()
        sheet["documents"].reverse()
        sheet["years"].reverse()
        self.assertEqual(run(), original)
        sheet["years"][0]["closed"] = ["2025-01-13"]
        with self.assertRaises(ValueError):
            run()
        sheet["years"].pop(0)
        sheet["documents"].pop(0)
        sheet["documents"][-1]["sha256"] = "a"*64
        with self.assertRaises(ValueError):
            run()
        data["sessions"][0]["calendar_known_at"] = data["sessions"][2]["open"]
        view = market(data, 1)
        early = run()
        data["sessions"][0]["calendar_review"]["documents"][0]["bytes"] += 2
        view = market(data, 1)
        self.assertEqual(run(), early)

    def test_bind_worksheet_and_calendar_separately_and_observe_submicrosecond_receipts(self):
        data = fixture(count=6)
        sheet = worksheet(data)
        view = market(data, 1)
        sheet["assembled_at"] = data["sessions"][1]["decision"]
        a = api.forecast_calendar(view, worksheet=sheet)
        sheet["documents"][0]["received_at"] = "2025-01-06T21:05:00.000000000Z"
        b = api.forecast_calendar(view, worksheet=sheet)
        self.assertNotEqual(a["worksheet"]["digest"], b["worksheet"]["digest"])
        self.assertEqual(a["calendar_digest"], b["calendar_digest"])
        sheet["documents"][0]["received_at"] = "2025-01-06T21:05:00.000000001Z"
        with self.assertRaises(ValueError):
            api.forecast_calendar(view, worksheet=sheet)

    def test_reject_inconsistent_or_inapplicable_claims_and_non_trade_tables(self):
        data = fixture(count=6)
        view = market(data, 1)
        for change in (
            lambda s: s.update(calendar_id="other"), lambda s: s.update(timezone="Europe/London"),
            lambda s: s.update(version=True), lambda s: s.update(exchange="XLON"),
            lambda s: s.update(assembled_at=data["sessions"][2]["decision"]),
            lambda s: s["years"][0].update(year=True), lambda s: s["years"][0].update(weekdays=[True, 2]),
            lambda s: s["years"][0].update(weekdays=[1, 1]), lambda s: s["years"][0].update(weekdays=[0]),
            lambda s: s["years"][0].update(special=["2026-01-05"]),
            lambda s: s["years"][0].update(special=["2025-01-05", "2025-01-05"]),
            lambda s: s["years"][0].update(special=["2025-01-18", "2025-01-05"]),
            lambda s: s["years"][0].update(hours_pending=["2025-01-18"]),
            lambda s: s["documents"][1].update(source_id="notice-0"),
            lambda s: s["documents"][1].update(sha256=s["documents"][0]["sha256"]),
            lambda s: s["documents"][1].update(url="untrusted"),
            lambda s: s["documents"][1].update(bytes=0),
            lambda s: s["trade_dates"][0].update(source_id="missing"),
            lambda s: s["trade_dates"][0].update(through="2025-01-12"),
            lambda s: s["trade_dates"][0].update(dates=None),
            lambda s: s["trade_dates"][0].update(settlements=["2025-01-13"]),
            lambda s: s["trade_dates"][0]["dates"].pop(),
            lambda s: s["trade_dates"][0]["dates"].insert(0, "2025-01-13"),
            lambda s: s["years"][0].update(hours_pending=["2025-01-14"]),
        ):
            sheet = worksheet(data)
            change(sheet)
            with self.subTest(change=change), self.assertRaises(ValueError):
                api.forecast_calendar(view, worksheet=sheet)

    def test_read_bounded_json_with_unique_keys(self):
        data = fixture(count=6)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / "dates.json"
            original = worksheet(data)
            filename.write_text(json.dumps(original))
            loaded = api.load_worksheet(filename)
            self.assertEqual(loaded, original)
            self.assertEqual(api.forecast_calendar(market(data, 1), worksheet=loaded)["worksheet"]["status"],
                             "review_required")
            for raw in ('{"version":1,"version":1}', 'null', '[]', ' ' * 1_000_001 + '{}'):
                filename.write_text(raw)
                with self.assertRaises(ValueError):
                    api.load_worksheet(filename)
