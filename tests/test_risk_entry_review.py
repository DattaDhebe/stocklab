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

    def test_quote_window_is_optional_and_ends_before_the_session_close(self):
        self.today.update(quote_open=stamp(-60), quote_close=stamp(-25))
        offsets = (-66, -60, -31, -30, -5)
        for data in (account(*(snapshot(i, 100) for i in offsets)), _book(*(_pair(i) for i in offsets))):
            with self.subTest(version=data["format"]):
                data["snapshots"][2]["compared_at"] = stamp(-26, 999999)
                self.coverage(data)
                baseline = self.review(data)["reviews"]
                self.assertTrue(all(r["entry_check"] == "within_limits" for r in baseline))
                data["proposal"]["require_entry_review"] = True
                before, valid, last, closed, end = self.review(data)["reviews"]
                for row, reason in ((before, "quote_not_open"), (closed, "no_quote_window"), (end, "session_closed")):
                    self.assertEqual(row["entry_review"]["reason"], reason)
                    self.assertEqual(row["entry_review"]["status"], "unavailable")
                    self.assertIsNone(row["entry_review"]["expires_at"])
                    self.assertEqual(row["entry_check"], "proposal_unavailable")
                    self.assertIsNone(row.get("joint_quantity"))
                    self.assertEqual(row["status"], "clear")
                for row in (valid, last):
                    self.assertEqual(row["entry_review"]["opens_at"], stamp(-60))
                    self.assertEqual(row["entry_review"]["expires_at"], stamp(-25))
                    self.assertEqual(row["entry_check"], "within_limits")
                self.assertEqual(closed["compared_at"], stamp(-25))

    def test_early_proposal_event_from_either_source_withholds_only_the_proposal(self):
        self.today.update(quote_open="2025-01-05T11:59:00-05:00", quote_close="2025-01-05T12:00:00-05:00")
        for side in ("primary", "secondary"):
            for data in (account(snapshot(-60, 100), snapshot(-30, 100)), _book(_pair(-60), _pair(-30))):
                with self.subTest(version=data["format"], side=side):
                    proposal = data["proposal"]
                    self.coverage(data)
                    data["snapshots"][0][side]["quotes"][-1]["event_at"] = stamp(-61, 999999)
                    baseline = self.review(data)["reviews"][0]
                    self.assertEqual(baseline["entry_check"], "within_limits")
                    proposal["require_entry_review"] = True
                    row, recovered = self.review(data)["reviews"]
                    self.assertEqual(row["entry_review"]["status"], "covered")
                    self.assertEqual(row["entry_review"]["opens_at"], stamp(-60))
                    self.assertEqual(row["proposal_reasons"], [f"{proposal['ticker']}/{side}_event_before_quote_open"])
                    self.assertEqual(row["entry_check"], "proposal_unavailable")
                    self.assertIsNone(row.get("joint_quantity"))
                    self.assertEqual(row["status"], "clear")
                    for name in ("primary", "secondary"):
                        self.assertNotIn("proposal", row[name])
                        self.assertEqual(row[name]["positions"], baseline[name]["positions"])
                        self.assertEqual(row[name]["equity"], baseline[name]["equity"])
                    self.assertEqual(recovered["entry_check"], "within_limits")

    def test_opening_comparison_rejects_both_early_events_without_reusing_them(self):
        self.today.update(quote_open=stamp(-60), quote_close=stamp())
        data = _book(_pair(-65), _pair(-30), _pair(-15))
        del data["snapshots"][1]["secondary"]["quotes"][1]["event_at"]
        data["proposal"]["require_entry_review"] = True
        self.coverage(data)
        first, second, last = self.review(data)["reviews"]
        self.assertEqual(first["compared_at"], stamp(-60))
        self.assertEqual(first["entry_review"]["status"], "covered")
        self.assertEqual(first["proposal_reasons"], [
            f"{_OTHER['ticker']}/{side}_event_before_quote_open" for side in ("primary", "secondary")
        ])
        self.assertIsNone(first["joint_quantity"])
        self.assertEqual(second["proposal_reasons"], [_OTHER["ticker"] + "/secondary_event_unknown"])
        self.assertIsNone(second["joint_quantity"])
        self.assertEqual(last["joint_quantity"], 10)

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

    def test_final_book_read_cannot_outlive_issuer_sector_or_holding_evidence(self):
        data = _book(_pair(-60))
        data["proposal"]["require_holding_reviews"] = True
        row = self.coverage(data)
        held = data["positions"][0]
        holding = dict(row, ticker=held["ticker"], issuer=held["issuer"])
        self.source["entry_reviews"].append(holding)
        self.source["sector_reviews"] = [dict(_OTHER, sector="services", received_at=stamp(-90),
                                              reviewed_at=stamp(-80), expires_at=stamp(3600))]
        # The holding update falls after comparison and exactly at the requested recheck.
        update = dict(holding, received_at=stamp(-40), reviewed_at=stamp(-30), complete=False)
        later = _Manifest({**self.source, "entry_reviews": [row, holding, update]})
        raw = json.dumps(data).encode()
        reformatted = json.dumps(data, indent=2).encode()

        def review_during_change(field, values):
            source = _Manifest(self.source)
            market = Evidence(source, SESSION, None).market()

            def read(path):
                if reader.call_count == 1:
                    return raw
                if field:
                    setattr(source, field, values)
                return reformatted

            with patch("stock_pick_lab.portfolio_risk._book_bytes", side_effect=read) as reader:
                return review_risk(market, self.path, risk_at=stamp(-30))

        baseline = review_during_change(None, None)
        self.assertEqual(baseline["reviews"][0]["proposal_window"]["quantity"], 10)
        for field, values, message in (
            ("entry_reviews", later.entry_reviews[1:2], "Entry evidence changed during risk review"),
            ("sector_reviews", (), "Market evidence changed during risk review"),
            ("entry_reviews", later.entry_reviews, "Entry evidence changed during risk recheck"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_during_change(field, values)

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
