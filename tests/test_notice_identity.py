"""A disputed classification cannot attach a warning to an unrelated issuer."""

import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import compare_strategies
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.notices import _schedule, review_notices
from tests.test_evidence import fixture
from tests.test_horizon_allocation import holding, market, offer, plans


class NoticeIdentityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "notices.json"
        self.prepare()

    def prepare(self, *profile):
        self.data = fixture(*profile, count=210)
        self.days = self.data["sessions"]
        self.ticker = self.data["listings"][0]["ticker"]
        self.event = {"id": "local-review", "ticker": self.ticker, "issuer": "CITY",
                      "published_at": self.days[198]["open"], "received_at": self.days[198]["close"],
                      "through": self.days[204]["date"]}
        self.data["sector_reviews"] = []

    def view(self, index=-1):
        data = {k: self.data[k] for k in ("exchange", "source_id", "calendar_id")}
        self.path.write_text(json.dumps({**data, "format": 1, "notices": [self.event]}), encoding="utf-8")
        return Evidence(_Manifest(self.data), date.fromisoformat(self.days[index]["date"]), None).market()

    def sector(self, index, issuer="OTHER", **changes):
        row = {"ticker": self.ticker, "issuer": issuer, "sector": "metals",
               "received_at": self.days[index]["open"], "reviewed_at": self.days[index]["close"],
               "expires_at": self.days[-1]["decision"], **changes}
        self.data["sector_reviews"].append(row)
        return row

    def test_first_purchase_waits_for_issuer_agreement_across_all_venues(self):
        for profile in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                        ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(profile=profile):
                self.prepare(*profile)
                unchanged, = self.view().candidates(199)
                self.sector(199)
                self.sector(201, "CITY")
                view = self.view()
                disputed, = view.candidates(199)
                self.assertEqual(disputed.get("sector_review"), "conflict")
                self.assertIsNone(disputed["sector"])
                self.assertIsNone(disputed["sector_index"])
                for key in ("status", "close", "stop", "target", "score", "features"):
                    self.assertEqual(disputed[key], unchanged[key])
                self.assertEqual(view.candidates(201)[0]["sector_review"], "current")
                report = review_notices(view, self.path)
                notice, = report["schedule"]
                self.assertNotIn("OTHER", json.dumps(notice))
                self.assertEqual(notice["first_close"], self.days[201]["date"])
                self.assertEqual(notice["second_close"], self.days[201]["date"])
                self.assertEqual(notice["identity_conflicts"], {"first_close": 2, "second_close": 1})
                control = compare_strategies(view)
                for cost in ("normal", "doubled"):
                    account = report[cost]["control"]
                    self.assertEqual(account, control[cost]["shared_cash"])
                    self.assertEqual(account["outcomes"], {"sector_unavailable": 1, "time": 1})

    def test_a_later_dispute_does_not_rewrite_the_first_review_or_apply_a_disputed_warning(self):
        first = self.view(199)
        cutoff = datetime.fromisoformat(self.days[199]["close"]) + timedelta(microseconds=1)
        self.sector(199, reviewed_at=cutoff.isoformat())
        self.sector(203, "CITY")
        schedule, active = _schedule(self.view(), self.path)
        notice, = schedule
        self.assertEqual(notice["first_close"], self.days[199]["date"])
        self.assertEqual(notice["second_close"], self.days[203]["date"])
        earlier = _schedule(first, self.path)[1]
        owner = self.ticker, "CITY"
        days = [date.fromisoformat(s["date"]) for s in self.days]
        self.assertEqual(earlier["first_close"][owner], {days[199]})
        self.assertEqual(active["first_close"][owner], {days[199], days[203], days[204]})
        self.assertEqual(active["second_close"][owner], {days[203], days[204]})
        self.assertEqual(self.view(199).evidence.sector_reviews[self.ticker], "conflict")

    def test_unrelated_or_future_claim_cannot_change_the_current_classification(self):
        baseline = self.view(199)
        self.sector(200)
        self.assertEqual(self.view(199).evidence.input_id, baseline.evidence.input_id)
        self.sector(198, ticker="XNAS:DIFFERENT")
        self.sector(198, received_at="2025-01-01T00:00:00Z", reviewed_at="2025-01-02T00:00:00Z")
        self.sector(199, reviewed_at=self.days[201]["decision"])
        view = self.view(199)
        self.assertEqual(view.candidates(199), baseline.candidates(199))
        self.assertEqual(_schedule(view, self.path), _schedule(baseline, self.path))

    def test_issuer_tie_survives_expiry_and_needs_a_strictly_later_correction(self):
        self.sector(199, "CITY")
        self.sector(199, expires_at=self.days[200]["open"])
        self.sector(202, "CITY")
        for _ in range(2):
            view = self.view()
            for index in (199, 200, 201):
                self.assertEqual(view.at(index).sector_reviews[self.ticker], "conflict")
            self.assertEqual(view.at(202).sector_reviews[self.ticker], "current")
            notice, = _schedule(view, self.path)[0]
            self.assertEqual(notice["first_close"], self.days[202]["date"])
            self.data["sector_reviews"].reverse()

    def test_recovery_waits_for_a_valid_close_even_after_the_issuer_is_reconciled(self):
        self.sector(199)
        self.sector(200, "CITY")
        session = self.days[200]
        session.update(calendar_known_at=session["open"], calendar_expires_at=session["close"])
        schedule, active = _schedule(self.view(), self.path)
        notice, = schedule
        for timing in ("first_close", "second_close"):
            self.assertEqual(notice[timing], self.days[201]["date"])
            self.assertNotIn(date.fromisoformat(session["date"]), active[timing][self.ticker, "CITY"])

    def test_disagreement_on_an_open_position_does_not_force_an_exit_or_erase_a_stop(self):
        self.event.update(published_at=self.days[199]["open"], received_at=self.days[199]["close"],
                          through=self.days[202]["date"])
        prior = self.view().candidates(199)[0]
        self.assertEqual(review_notices(self.view(), self.path)["normal"]["first_close"]["exit_attempts"], 1)
        self.sector(200)
        for stopped in (False, True):
            if stopped:
                self.data["bars"][2 * 201]["low"] = prior["stop"] - 1
            report = review_notices(self.view(), self.path)
            notice, = report["schedule"]
            self.assertIsNone(notice["first_close"])
            self.assertIsNone(notice["second_close"])
            for cost in ("normal", "doubled"):
                case = report[cost]
                self.assertEqual(case["first_close"]["exit_attempts"], 0)
                self.assertEqual(case["first_close"]["account"], case["control"])
                self.assertEqual(case["control"]["outcomes"]["stop" if stopped else "time"], 1)

    def test_new_and_held_claims_cannot_establish_room_for_an_additional_position(self):
        for symbol, reason in (("A", "sector_unavailable"), ("H", "held_sector_unavailable")):
            data = fixture(count=128)["sessions"][-1]
            claim = {"ticker": "XNAS:" + symbol, "issuer": "DISPUTED", "sector": "other",
                     "received_at": data["open"], "reviewed_at": data["close"],
                     "expires_at": "2026-01-01T00:00:00Z"}
            disputed = market(sector_reviews=[claim])
            for method in ("rank", "skip", "optimize"):
                with self.subTest(symbol=symbol, method=method):
                    entry, = plans(disputed, [offer()], [] if symbol == "A" else [holding()], allocation=method)
                    self.assertEqual((entry["reason"], entry["quantity"]), (reason, 0))
