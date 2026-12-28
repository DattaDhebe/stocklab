"""Check declared clocks without treating a local screen as witnessed evidence."""

import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.archive import review_archive
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import _record, capture, evaluate
from tests.test_evidence import fixture

_PROFILES = (
    ("XNAS", "America/New_York", "USD", 1, 1),
    ("XLON", "Europe/London", "GBP", .01, 1),
    ("XTKS", "Asia/Tokyo", "JPY", 1, 100),
    ("NSE", "Asia/Kolkata", "INR", 1, 1),
)


class CaptureTimingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def market(self, profile=_PROFILES[0], count=215):
        data = fixture(*profile, count=count)
        path = self.root / "panel.json"
        path.write_text(json.dumps(data), encoding="utf8")
        return load_evidence(path, date.fromisoformat(data["sessions"][-1]["date"])).market()

    def record(self, market, index, instant, *, span=None):
        day = market.sessions[index]
        record = _record(market, day, instant.isoformat(), 3, 5, None, economic=True, calendar_sessions=span)
        path = self.root / f"{day}.json"
        path.write_text(json.dumps(record), encoding="utf8")
        return path

    def test_one_microsecond_before_open_and_exact_open_on_four_venues(self):
        for profile in _PROFILES:
            market = self.market(profile)
            calendar = market.evidence._source.calendar
            opening = calendar[market.sessions[200]].opening
            end = calendar[market.sessions[204]].decision
            for instant, status in ((opening - timedelta(microseconds=1), "before_open"),
                                    (opening, "at_or_after_open"), (end, "at_or_after_open")):
                with self.subTest(exchange=profile[0], stamp=instant):
                    path = self.record(market, 199, instant)
                    value = evaluate(market, path)
                    timing = value["capture_timing"]
                    self.assertEqual(timing["status"], status)
                    self.assertEqual(timing["next_open_utc"], opening.isoformat())
                    self.assertEqual(timing["horizon_decision_utc"], end.isoformat())
                    self.assertIs(timing["at_or_after_horizon"], instant == end)
                    self.assertFalse(value["verified_forward"] or value["verified_accuracy"])

    def test_capture_and_evaluation_use_the_same_original_calendar_even_when_pending(self):
        market = self.market()
        signal = market.at(199).market()
        path = self.root / "saved.json"
        with patch("stock_pick_lab.snapshot.datetime", wraps=datetime) as clock:
            clock.now.return_value = signal.evidence.cutoff
            result = capture(signal, path, economic=True)
        before = path.read_bytes()
        self.assertNotIn("capture_timing", json.loads(before))
        timing = result["capture_timing"]
        self.assertEqual(timing["status"], "before_open")
        self.assertEqual(evaluate(signal, path)["capture_timing"], timing)
        self.assertEqual(evaluate(market, path)["capture_timing"], timing)
        group = review_archive(signal, [path])["capture_timing"]["before_open"]
        self.assertEqual((group["dates"], group["pending_dates"], group["selected"]), (1, 1, 1))
        self.assertEqual(group["normal"]["pending"], 1)
        self.assertIsNone(group["doubled"]["hit_rate_pct"])
        self.assertEqual(before, path.read_bytes())

    def test_appending_sessions_cannot_supply_a_missing_original_deadline(self):
        market = self.market()
        for span in (0, 1, 4):
            path = self.record(market, 199, market.at(204).cutoff, span=span)
            timing = evaluate(market, path)["capture_timing"]
            self.assertEqual(timing["status"], "at_or_after_open" if span else "unknown")
            self.assertIs(timing["next_open_utc"] is None, span == 0)
            self.assertIsNone(timing["horizon_decision_utc"])
            self.assertIsNone(timing["at_or_after_horizon"])

    def test_csv_dates_do_not_establish_timing_for_either_policy(self):
        dated = self.market()
        daily = Market(dated.evidence.raw_bars, dated.sessions[199], dated.benchmark)
        for economic in (False, True):
            path = self.root / f"csv-{economic}.json"
            capture(daily, path, economic=economic)
            timing = evaluate(daily, path)["capture_timing"]
            self.assertEqual(timing["status"], "unknown")
            self.assertIsNone(timing["next_open_utc"])
            self.assertIsNone(timing["at_or_after_horizon"])
        audit = review_archive(daily, [path])["capture_timing"]
        self.assertEqual(audit["unknown"]["dates"], 1)
        self.assertEqual(audit["before_open"]["dates"], 0)
        self.assertIsNone(audit["before_open"]["normal"]["hit_rate_pct"])

    def test_mixed_archive_keeps_every_grade_and_abstention_under_both_costs(self):
        market = self.market()
        items = [self.record(market, 198, market.at(198).cutoff),
                 self.record(market, 199, market.at(199).cutoff),
                 self.record(market, 204, market.at(209).cutoff),
                 self.record(market, 209, market.at(209).cutoff, span=0)]
        report = review_archive(market, items[::-1])
        audit = report["capture_timing"]
        groups = [audit[k] for k in ("before_open", "at_or_after_open", "unknown")]
        self.assertEqual([g["dates"] for g in groups], [2, 1, 1])
        self.assertEqual([g["selected"] for g in groups], [1, 1, 1])
        self.assertEqual([g["abstentions"] for g in groups], [1, 0, 0])
        self.assertEqual(audit["at_or_after_horizon_dates"], 1)
        self.assertEqual(audit["unknown_horizon_dates"], 1)
        self.assertEqual(list(audit["by_date"]), [str(market.sessions[i]) for i in (198, 199, 204, 209)])
        for name in ("normal", "doubled"):
            for key in ("signals", "pending", "completed", "skipped", "unfilled", "unresolved", "wins"):
                self.assertEqual(sum(g[name][key] for g in groups), report[name]["picks"][key])
            self.assertEqual(groups[0][name]["completed"], 1)
            self.assertEqual(groups[1][name]["completed"], 1)
            self.assertIsNotNone(groups[0][name]["wilson_95_pct"])
        self.assertEqual(report, review_archive(market, items))
        json.dumps(report, allow_nan=False)

    def test_historical_winners_cannot_supply_before_open_results(self):
        market = self.market()
        snapshots = [self.record(market, i, market.at(214).cutoff) for i in (199, 204)]
        report = review_archive(market, snapshots, scheduled=True)
        audit = report["capture_timing"]
        self.assertEqual(audit["at_or_after_horizon_dates"], 2)
        self.assertEqual(audit["at_or_after_open"]["normal"]["wins"], 2)
        self.assertIsNone(audit["before_open"]["normal"]["hit_rate_pct"])
        self.assertEqual(report["schedule_comparison"]["normal"]["top_3"]["completed"], 2)
        self.assertFalse(report["verified_accuracy"] or report["verified_forward"])
