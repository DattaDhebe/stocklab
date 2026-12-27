"""Response windows are chosen before looking at returns or availability."""

import json
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import EvidenceMarket
from tests.test_evidence import fixture


class ReactionTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name, "events.json")
        self.data = fixture(count=38)
        self.sessions = self.data["sessions"]
        self.cli = parser()

    def add(self, i, key, **extra):
        clock = self.sessions[i]["open"].replace("09:00", "08:00")
        row = {"ticker": "XNAS:007.A", "issuer": "CITY", "score": .2, "id": key,
               "published_at": clock, "received_at": clock}
        self.data["sentiment"].append({**row, **extra})

    def review(self, *options, end=-1):
        self.path.write_text(json.dumps(self.data))
        return run(self.cli.parse_args(["review-reactions", "--evidence", str(self.path),
                                        "--as-of", self.sessions[end]["date"], *options]))

    def test_same_start_is_one_observation_and_schedules_ignore_future_prices(self):
        for i in range(24, 31):
            self.add(i, str(i))
        self.add(24, "second")
        self.add(24, "24")  # repeated receipt
        self.add(24, "24", revision=1, received_at=self.sessions[26]["close"], score=-.3)
        self.data["bars"] = [b for b in self.data["bars"] if b["ticker"] == "INDEX:LOCAL"
                             or b["date"] != self.sessions[24]["date"]]
        result = self.review()
        self.assertFalse(result["verified_accuracy"] or result["trading_authority"] or result["automatic_promotion"])
        self.assertEqual(result["claims"]["unique"], 8)
        sample = result["available"]["sentiment"]
        self.assertEqual((sample["groups"], sample["reports"]), (7, 8))
        self.assertEqual(sample["details"][0]["reports"], 2)
        schedules = sample["spacing"]
        for width, n in (("1", 7), ("3", 3), ("5", 2)):
            table = schedules[width]
            self.assertEqual(table["kept"]["groups"], n)
            self.assertEqual(table["excluded"]["groups"], 7 - n)
            for key in ("1", "3", "5"):
                row = table["kept"]["horizons"][key]
                self.assertEqual(row["priced"] + row["pending"] + row["unavailable"], n)
        self.assertEqual(schedules["5"]["kept"]["horizons"]["5"]["unavailable"], 1)
        self.assertEqual(schedules["5"]["kept"]["horizons"]["5"]["priced"], 1)
        self.assertIn(5, sample["details"][5]["retained_at"])
        self.assertNotIn(5, sample["details"][4]["retained_at"])
        compact = self.review("--reaction-limit", "0")
        self.assertEqual(compact["review_id"], result["review_id"])
        self.assertEqual(compact["available"]["sentiment"]["details"], [])
        self.assertEqual(compact["available"]["sentiment"]["spacing"], schedules)

    def test_open_is_mixed_friday_close_and_weekend_share_monday(self):
        self.add(4, "mixed", published_at=self.sessions[4]["open"], received_at=self.sessions[4]["open"])
        self.add(5, "after", published_at=self.sessions[5]["close"], received_at=self.sessions[5]["close"])
        weekend = "2025-01-11T17:00:00Z"
        self.add(5, "weekend", published_at=weekend, received_at=weekend)
        result = self.review()
        thursday, monday = result["publication"]["sentiment"]["details"]
        self.assertEqual(thursday["start"], self.sessions[5]["date"])
        self.assertEqual(thursday["mixed_day"]["end"], self.sessions[4]["date"])
        self.assertEqual(monday["start"], "2025-01-13")
        self.assertEqual(monday["reports"], 2)
        self.assertIsNone(monday["mixed_day"])

    def test_verification_and_review_delays_change_response_session(self):
        released = self.sessions[22]["open"].replace("09:00", "08:59")
        self.add(22, "delay", published_at=released, received_at=released,
                 verification_received_at=self.sessions[22]["close"])
        self.data["filings"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "published_at": released,
                                 "received_at": released, "reviewed_at": self.sessions[23]["decision"],
                                 "period_end": "2024-12-31", "currency": "USD", "scope": "group",
                                 "basis": "cash", "period": "quarter"}]
        result = self.review()
        for kind, index in (("sentiment", 23), ("filings", 24)):
            row, = result["publication"][kind]["details"]
            self.assertEqual(row["start"], self.sessions[22]["date"])
            self.assertEqual(row["horizons"]["1"]["excess_pp"], 0)
            later, = result["available"][kind]["details"]
            self.assertEqual(later["start"], self.sessions[index]["date"])
            self.assertEqual(later["baseline_pairs"], 20)
        early = self.review(end=22)
        self.assertEqual(early["publication"]["filings"]["reports"], 0)
        self.assertEqual(early["available"]["sentiment"]["awaiting_start"], 1)
        pending, = early["publication"]["sentiment"]["details"]
        self.assertEqual(pending["horizons"]["5"]["status"], "pending")

    def test_conflicts_unknown_issuer_and_first_day_are_visible(self):
        self.add(1, "repeat")
        self.add(1, "repeat", score=-.5)
        self.add(2, "other", issuer="OTHER")
        self.add(0, "first")
        self.add(0, "earlier", published_at="2024-12-30T12:00:00Z", received_at="2024-12-31T12:00:00Z")
        report = self.review()
        self.assertEqual(report["claims"]["conflicts"], 1)
        sample = report["available"]["sentiment"]
        self.assertEqual(sample["before_calendar"], 1)
        self.assertEqual(sample["groups"], 2)
        self.assertEqual([r["horizons"]["1"]["reason"] for r in sample["details"]],
                         ["missing_previous_close", "issuer_unknown"])

    def test_late_dispute_cannot_move_a_response_to_the_next_headline(self):
        self.add(22, "first")
        self.add(23, "second")
        self.add(22, "first", score=-.8, received_at=self.sessions[30]["open"])
        before = self.review(end=29)["available"]["sentiment"]
        after = self.review(end=31)["available"]["sentiment"]
        self.assertEqual([r["retained_at"] for r in before["details"]],
                         [r["retained_at"] for r in after["details"]])
        self.assertEqual(after["details"][0]["horizons"]["5"]["reason"], "disclosure_conflict")
        self.assertEqual(after["spacing"]["5"]["kept"]["horizons"]["5"]["priced"], 0)
        self.assertEqual(after["spacing"]["5"]["excluded"]["horizons"]["5"]["priced"], 1)
        self.add(22, "independent")
        group = self.review()["available"]["sentiment"]["details"][0]
        self.assertEqual(group["conflicted_reports"], 1)
        self.assertEqual(group["horizons"]["5"]["status"], "priced")

    def test_mixed_reports_reuse_the_same_daily_views_across_listings(self):
        for i in range(8):
            stamp = self.sessions[24]["open"]
            self.add(24, str(i), ticker=f"XNAS:ITEM{i}", published_at=stamp, received_at=stamp)
        with patch.object(EvidenceMarket, "at", autospec=True, side_effect=EvidenceMarket.at) as at:
            sample = self.review()["available"]["sentiment"]
            self.assertEqual(sample["groups"], 8)
            self.assertLessEqual(at.call_count, 10)

    def test_cannot_date_the_review_in_the_future(self):
        with patch("stock_pick_lab.reactions.datetime") as clock:
            clock.now.return_value = datetime(2025, 1, 7, tzinfo=UTC)
            with self.assertRaisesRegex(ValueError, "future"):
                self.review()

    def test_invalid_detail_limit_and_server_opt_in(self):
        for n in ("-1", "101"):
            with self.assertRaisesRegex(ValueError, "0 to 100"):
                self.review("--reaction-limit", n)
        self.review()
        with self.assertRaisesRegex(ValueError, "--reactions"):
            run(self.cli.parse_args(["serve", "--evidence", str(self.path), "--as-of",
                                     self.sessions[-1]["date"], "--reaction-limit", "0"]))
