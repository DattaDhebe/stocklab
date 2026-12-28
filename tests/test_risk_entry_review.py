"""Optional proposal coverage is checked at each historical quote comparison."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import _review, review_risk
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair


class RiskEntryReviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "account.json"
        self.source = fixture(count=1)
        self.source["listings"].append({**self.source["listings"][0], **_OTHER})
        self.today = self.source["sessions"][0]
        self.prior = {"date": "2025-01-03", "open": "2025-01-03T09:00:00-05:00",
                      "close": "2025-01-03T16:00:00-05:00", "actions_reviewed_at": "2025-01-03T16:02:00-05:00",
                      "decision": "2025-01-03T16:05:00-05:00"}
        self.source["sessions"].insert(0, self.prior)
        for day in (self.prior, self.today):
            day.update(calendar_known_at=self.prior["open"], calendar_expires_at=stamp(7200))
        self.today["actions_reviewed_at"] = stamp(-600)
        for listing in self.source["listings"]:
            listing["from"] = self.prior["date"]
            self.source["bars"].append(dict(self.source["bars"][0], ticker=listing["ticker"], issuer=listing["issuer"],
                                            date=self.prior["date"], received_at=self.prior["actions_reviewed_at"]))

    def coverage(self, data, **changes):
        row = {k: data["proposal"][k] for k in ("ticker", "issuer")}
        row.update({"from": str(SESSION), "through": str(SESSION), "received_at": self.prior["close"],
                    "reviewed_at": self.prior["decision"], "expires_at": stamp(3600),
                    "source_expires_at": stamp(5400), "basis_expires_at": stamp(7200), "complete": True, **changes})
        self.source["entry_reviews"] = [row]
        return row

    def review(self, data, pin=None):
        market = Evidence(_Manifest(self.source), SESSION, None).market()
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return review_risk(market, self.path, prior_risk_id=pin)

    def test_missing_coverage_blocks_only_the_proposal_in_both_formats(self):
        for data in (account(snapshot(-60, 100)), _book(_pair(-60))):
            with self.subTest(version=data["format"]):
                baseline = self.review(data)["reviews"][0]
                self.assertNotIn("entry_review", baseline)
                self.assertEqual(baseline["entry_check"], "within_limits")
                data["proposal"]["require_entry_review"] = True
                row = self.review(data)["reviews"][0]
                self.assertEqual(row["status"], "clear")
                self.assertEqual(row["entry_check"], "proposal_unavailable")
                self.assertEqual(row["entry_review"]["status"], "unavailable")
                self.assertIn(data["proposal"]["ticker"] + "/entry_review_unavailable", row["proposal_reasons"])
                self.assertIsNone(row.get("joint_quantity"))
                for side in ("primary", "secondary"):
                    self.assertNotIn("proposal", row[side])
                    self.assertEqual(row[side]["equity"], baseline[side]["equity"])
                    self.assertEqual(row[side]["positions"], baseline[side]["positions"])

    def test_explicit_false_is_optional_and_only_a_proposal_accepts_a_boolean(self):
        for data in (account(snapshot(-60, 100)), _book(_pair(-60))):
            data["proposal"]["require_entry_review"] = False
            row, = self.review(data)["reviews"]
            self.assertNotIn("entry_review", row)
            self.assertEqual(row["entry_check"], "within_limits")
            for value in (None, 0, 1, "true", [], {}):
                data["proposal"]["require_entry_review"] = value
                with self.subTest(value=value, version=data["format"]), self.assertRaises(ValueError):
                    self.review(data)
            data["proposal"].pop("require_entry_review")
            data["positions"][0]["require_entry_review"] = True
            with self.assertRaises(ValueError):
                self.review(data)

    def test_review_visibility_and_expiry_use_each_comparison_clock(self):
        data = _book(_pair(-120), _pair(-60), _pair(-30))
        data["proposal"]["require_entry_review"] = True
        self.coverage(data, received_at=stamp(-90), reviewed_at=stamp(-55), expires_at=stamp(-25))
        before, valid, expired = self.review(data)["reviews"]
        for row in (before, expired):
            self.assertEqual(row["entry_review"]["status"], "unavailable")
            self.assertEqual(row["entry_check"], "proposal_unavailable")
            self.assertIsNone(row["joint_quantity"])
        self.assertEqual(valid["entry_review"]["status"], "covered")
        self.assertEqual(valid["entry_review"]["session"], str(SESSION))
        self.assertEqual(valid["entry_review"]["expires_at"], stamp(-25))
        self.assertEqual(valid["joint_quantity"], 10)
        self.assertFalse(valid["proposal_reasons"])

    def test_only_visible_opted_in_evidence_is_bound_to_the_prefix(self):
        for data in (account(snapshot(-60, 100)), _book(_pair(-60))):
            with self.subTest(version=data["format"]):
                self.source.pop("entry_reviews", None)
                baseline = self.review(data)
                self.coverage(data)
                self.assertEqual(baseline, self.review(data))
                data["proposal"]["require_entry_review"] = True
                result = self.review(data)
                original, = result["reviews"]
                self.assertEqual(original["entry_check"], "within_limits")
                self.assertEqual(original["entry_review"]["status"], "covered")
                self.assertIsInstance(original["entry_review"]["review_id"], str)
                self.coverage(data, expires_at=stamp(3601))
                with self.assertRaisesRegex(ValueError, "prior"):
                    self.review(data, result["risk_id"])
                self.source.pop("entry_reviews")
                missing = self.review(data)
                self.coverage(data, received_at=stamp(-50), reviewed_at=stamp(-40))
                data["snapshots"].append(snapshot(-30, 100) if data["format"] == 1 else _pair(-30))
                extended = self.review(data, missing["risk_id"])
                self.assertTrue(extended["prior_verified"])
                self.assertEqual(extended["reviews"][0], missing["reviews"][0])
                self.assertEqual(extended["reviews"][1]["entry_check"], "within_limits")

    def test_session_close_is_exclusive_and_never_rolls_forward(self):
        data = _book(_pair(-6), _pair(-5))
        data["snapshots"][0]["compared_at"] = stamp(-1, 999999)
        data["proposal"]["require_entry_review"] = True
        self.coverage(data)
        early, closed = self.review(data)["reviews"]
        self.assertEqual(early["entry_review"]["status"], "covered")
        self.assertEqual(early["joint_quantity"], 10)
        self.assertEqual(closed["compared_at"], stamp())
        self.assertEqual(closed["entry_review"]["session"], str(SESSION))
        self.assertEqual(closed["entry_review"]["status"], "unavailable")
        self.assertEqual(closed["entry_review"]["reason"], "session_closed")
        self.assertIsNone(closed["joint_quantity"])

    def test_final_verification_detects_a_changed_review_outside_the_market_id(self):
        data = _book(_pair(-60))
        data["proposal"]["require_entry_review"] = True
        self.coverage(data)

        def change_after_replay(market, *args):
            result = _review(market, *args)
            market.evidence._source.entry_reviews = ()
            return result

        with (patch("stock_pick_lab.portfolio_risk._review", change_after_replay),
              self.assertRaisesRegex(ValueError, "changed during risk review")):
            self.review(data)

    def test_explicit_current_calendar_is_required_only_for_the_new_entry(self):
        data = _book(_pair(-60))
        data["proposal"]["require_entry_review"] = True
        self.coverage(data)
        del self.today["calendar_known_at"], self.today["calendar_expires_at"]
        row, = self.review(data)["reviews"]
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["entry_review"]["reason"], "calendar_unavailable")
        self.assertEqual(row["entry_check"], "proposal_unavailable")
        self.assertIsNone(row["joint_quantity"])

    def test_known_split_blocks_new_sizing_without_changing_the_holding(self):
        data = _book(_pair(-60))
        self.coverage(data)
        self.source["actions"] = [{**_OTHER, "kind": "split", "ex_date": str(SESSION), "numerator": 2,
                                   "denominator": 1, "known_at": self.prior["decision"]}]
        data["proposal"]["require_entry_review"] = True
        row, = self.review(data)["reviews"]
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["entry_review"]["status"], "blocked")
        self.assertEqual(row["entry_review"]["actions"][0]["kind"], "split")
        self.assertIn(_OTHER["ticker"] + "/entry_review_blocked", row["proposal_reasons"])
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["primary"]["equity"], "2000")

    def test_missing_review_never_masks_a_carried_stop_or_breach(self):
        data = _book(_pair(-60, held=90))
        prior = Evidence(_Manifest(self.source), date.fromisoformat(self.prior["date"]), None)
        listing = data["snapshots"][0]["listings"][0]
        listing["protection"] = {"signal_date": self.prior["date"], "input_id": prior.input_id,
                                 "observed_at": self.prior["decision"], "stop": 96, "target": 110, "pending": None}
        data["proposal"]["require_entry_review"] = True
        result = self.review(data)
        row, = result["reviews"]
        self.assertEqual(result["first_breaches"], {"daily_loss": stamp(-55)})
        self.assertEqual(row["status"], "suspended")
        self.assertEqual(row["protection"][listing["ticker"]]["trigger"], "stop")
        self.assertEqual(row["entry_review"]["status"], "unavailable")
        self.assertIsNone(row["joint_quantity"])
