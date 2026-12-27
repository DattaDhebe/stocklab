"""Synthetic event timing, unchanged signals and full-account comparisons."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.economics import compare_strategies
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.notices import review_notices
from tests.test_evidence import fixture


class NoticeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.evidence = Path(folder.name) / "data.json"
        self.notices = Path(folder.name) / "warnings.json"
        self.configure("XNAS", "America/New_York", "USD")

    def configure(self, venue, zone, code, count=210):
        self.data = fixture(venue, zone, code, count=count)
        self.sessions = self.data["sessions"]
        self.ticker = self.data["listings"][0]["ticker"]
        self.event = {"id": "review-1", "ticker": self.ticker, "issuer": "CITY",
                      "published_at": self.sessions[198]["open"], "received_at": self.sessions[198]["close"],
                      "through": self.sessions[199]["date"]}
        self.manifest = {"format": 1, "exchange": venue, "source_id": self.data["source_id"],
                         "calendar_id": self.data["calendar_id"], "notices": [self.event]}

    def market(self):
        self.evidence.write_text(json.dumps(self.data), encoding="utf-8")
        self.notices.write_text(json.dumps(self.manifest), encoding="utf-8")
        return load_evidence(self.evidence, date.fromisoformat(self.sessions[-1]["date"])).market()

    def review(self):
        return review_notices(self.market(), self.notices)

    def test_international_controls_bind_to_the_same_original_offers(self):
        for venue in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(profile=venue):
                self.configure(*venue)
                market = self.market()
                original = compare_strategies(market)
                report = review_notices(market, self.notices)
                self.assertFalse(report["verified_accuracy"])
                self.assertEqual(report["common_horizon"], original["common_horizon"])
                self.assertEqual(report["offers"], 2)
                self.assertEqual(report["schedule"][0]["first_close"], self.sessions[199]["date"])
                self.assertIsNone(report["schedule"][0]["second_close"])
                for cost in ("normal", "doubled"):
                    control = original[cost]["shared_cash"]
                    self.assertEqual(report[cost]["control"], control)
                    self.assertEqual(report[cost]["first_close"]["account"]["skipped"], 1)
                    self.assertEqual(report[cost]["first_close"]["withdrawn"], 1)
                    self.assertEqual(report[cost]["second_close"]["account"], control)
                    for name in ("first_close", "second_close"):
                        case = report[cost][name]
                        common = case["common_horizon"]
                        self.assertEqual(common["status"], "complete")
                        self.assertEqual(common["full_net_difference"], case["net_difference"])
                        self.assertEqual(common["baseline"]["ending_cash"], control["ending_cash"])
                        self.assertEqual(common["alternative"]["ending_cash"], case["account"]["ending_cash"])
                self.assertEqual(market.context(), report["context"])

    def test_late_receipt_cannot_cancel_a_previous_opening(self):
        late = datetime.fromisoformat(self.sessions[199]["close"]) + timedelta(microseconds=1)
        self.event.update(received_at=late.isoformat(), through=self.sessions[202]["date"])
        report = self.review()
        for name in ("first_close", "second_close"):
            branch = report["normal"][name]
            self.assertEqual(report["schedule"][0][name], self.sessions[200]["date"])
            self.assertEqual(branch["withdrawn"], 0)
            self.assertEqual(branch["account"]["outcomes"]["issuer_notice_exit"], 1)
            self.assertEqual(branch["first_review_effect"], self.sessions[200]["date"])
            self.assertEqual(branch["exit_attempts"], 1)
        self.assertEqual(report["normal"]["first_close"], report["normal"]["second_close"])

    def test_future_decision_cannot_release_a_notice_comparison(self):
        market = self.market()
        final = market.evidence.standard_decision
        with patch("stock_pick_lab.notices.datetime") as clock:
            clock.now.return_value = final - timedelta(microseconds=1)
            with self.assertRaisesRegex(ValueError, "completed session"):
                review_notices(market, self.notices)
            clock.now.return_value = final
            self.assertEqual(review_notices(market, self.notices)["windows"], 2)

    def test_receipt_and_issuer_mapping_must_both_be_known_at_the_review_close(self):
        close = datetime.fromisoformat(self.sessions[199]["close"]).astimezone(UTC)
        prefix = close.isoformat()[:-6]
        self.sessions[199]["close"] = prefix + ".123456Z"
        self.event["through"] = self.sessions[202]["date"]
        for row, key in ((self.event, "received_at"), (self.data["listings"][0], "known_at")):
            original = row[key]
            with self.subTest(clock=key):
                row[key] = prefix + ".123456000Z"
                exact = self.review()
                self.assertEqual(exact["schedule"][0]["first_close"], self.sessions[199]["date"])
                self.assertEqual(exact["normal"]["first_close"]["withdrawn"], 1)
                row[key] = prefix + ".123457000Z"
                later = self.review()
                self.assertEqual(later["schedule"][0]["first_close"], self.sessions[200]["date"])
                self.assertEqual(later["normal"]["first_close"]["withdrawn"], 0)
                self.assertEqual(later["normal"]["first_close"]["exit_attempts"], 1)
                for suffix in (".123456001Z", ".123456+00:60"):
                    row[key] = prefix + suffix
                    with self.assertRaisesRegex(ValueError, "timestamp"):
                        self.review()
            row[key] = original

    def test_no_replacement_by_the_fourth_qualified_stock(self):
        self.configure("XNAS", "America/New_York", "USD", 205)
        stock = self.data["listings"][0]
        bars = [r for r in self.data["bars"] if r["ticker"] == self.ticker]
        for i in range(3):
            key = {"ticker": f"XNAS:Z{i}", "issuer": f"B{i}"}
            self.data["listings"].append({**stock, **key})
            self.data["bars"].extend({**row, **key} for row in bars)
        report = self.review()
        self.assertEqual((report["eligible"], report["offers"]), (4, 3))
        branch = report["normal"]["first_close"]
        self.assertEqual(branch["account"]["selected"], 3)
        self.assertEqual(branch["account"]["outcomes"]["issuer_notice"], 1)
        self.assertEqual(branch["withdrawn"], 1)

    def test_warning_cannot_claim_to_remove_an_unaffordable_offer(self):
        report = review_notices(self.market(), self.notices, capital=100)
        for cost in ("normal", "doubled"):
            arm = report[cost]["first_close"]
            self.assertEqual(arm["flagged_offers"], 1)
            self.assertEqual(arm["withdrawn"], 0)
            self.assertEqual(arm["retained_offers"], report["offers"])
            self.assertEqual(arm["account"], report[cost]["control"])
            self.assertIsNone(arm["first_review_effect"])

    def test_late_signal_prices_remain_visible_in_the_coverage_audit(self):
        self.data["bars"][2 * 199]["received_at"] = self.sessions[200]["close"]
        market = self.market()
        report = review_notices(market, self.notices)
        original = compare_strategies(market)
        self.assertEqual(report["decision_coverage"], original["decision_coverage"])
        self.assertEqual(report["decision_coverage"]["abstentions_with_gaps"], 1)
        self.assertEqual(report["decision_coverage"]["dates_without_detected_gaps"], 1)
        self.assertEqual(report["decision_coverage"]["dates_by_reason"]["missing_session"], 1)
        self.assertEqual(report["normal"]["control"], original["normal"]["shared_cash"])

    def test_missing_venue_review_survives_listing_exemption(self):
        self.data["listings"][0]["eligible"] = False
        self.sessions[199].pop("actions_reviewed_at")
        self.sessions[199].update(calendar_known_at=self.sessions[198]["open"],
                                  calendar_expires_at=self.sessions[199]["close"])
        coverage = self.review()["decision_coverage"]
        self.assertEqual(coverage["dates_by_reason"],
                         {"actions_unknown": 2, "calendar_expired": 1, "calendar_history_gap": 1})
        self.assertEqual(coverage["gaps"][0]["affected_listings"], 0)

    def test_earlier_settled_review_effect_does_not_value_an_unresolved_control(self):
        self.manifest["notices"].append(dict(
            self.event, id="next", published_at=self.sessions[204]["open"],
            received_at=self.sessions[204]["close"], through=self.sessions[207]["date"]))
        # Both reviews exit the second position before the missing observation.
        self.data["bars"].pop(2 * 208)
        report = self.review()
        for cost in ("normal", "doubled"):
            for name in ("first_close", "second_close"):
                case = report[cost][name]
                self.assertTrue(case["completed_after_review"])
                self.assertIsNone(case["net_difference"])
                self.assertIsNone(case["paired"])
                common = case["common_horizon"]
                self.assertEqual(common["first_unknown"], ["control"])
                self.assertEqual(common["last_common_end"], self.sessions[204]["date"])
                self.assertEqual(common["first_excluded_end"], self.sessions[209]["date"])
                self.assertEqual(common["baseline"]["completed"], 1)
                self.assertEqual(common["alternative"]["completed"], int(name == "second_close"))
                self.assertIsNone(common["full_net_difference"])
                if name == "first_close":
                    self.assertEqual(common["alternative"]["skipped"], 1)
                    self.assertEqual(common["alternative"]["ending_cash"], 100000)
                    self.assertEqual(common["common_net_difference"], -common["baseline"]["cash_change"])

    def test_missing_exit_and_missing_control_never_create_a_profit_difference(self):
        self.event.update(published_at=self.sessions[199]["open"], received_at=self.sessions[199]["close"],
                          through=self.sessions[202]["date"])
        self.data["bars"].pop(2 * 202)
        results = self.review()["normal"]
        self.assertIsNone(results["control"]["ending_cash"])
        self.assertIsNotNone(results["first_close"]["account"]["ending_cash"])
        self.assertIsNone(results["second_close"]["account"]["ending_cash"])
        self.assertEqual(results["second_close"]["exit_attempts"], 1)
        for name in ("first_close", "second_close"):
            self.assertIsNone(results[name]["net_difference"])
            self.assertIsNone(results[name]["paired"])
            self.assertEqual(results[name]["common_horizon"]["status"], "no_common_window")
            self.assertIsNone(results[name]["common_horizon"]["common_net_difference"])

    def test_future_notice_is_invisible_and_events_cannot_cross_issuers(self):
        original = self.review()
        item = dict(self.event, id="later", received_at="2032-01-01T00:00:00Z")
        self.manifest["notices"].append(item)
        self.assertEqual(original, self.review())
        item["published_at"] = "2032-02-18T00:00:00Z"
        self.assertEqual(original, self.review())
        self.manifest["notices"].pop()
        for changes in ({"issuer": "ANOTHER"}, {"ticker": "XLON:007.A"},
                        {"received_at": "2001-12-20T00:00:00Z"}, {"through": "1999-01-01"},
                        {"published_at": "2025-01-01T09:00:00+05:75"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.manifest["notices"] = [{**self.event, **changes}]
                self.review()
        self.manifest["notices"] = [self.event, self.event]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.review()

    def test_later_ticker_reuse_preserves_only_unambiguous_notices(self):
        listing = self.data["listings"][0]
        listing["through"] = self.sessions[204]["date"]
        later = {**listing, "issuer": "OTHER", "known_at": self.sessions[205]["open"],
                 "from": self.sessions[205]["date"], "through": self.sessions[-1]["date"]}
        self.data["listings"].insert(0, later)
        for row in self.data["bars"][410::2]:
            row["issuer"] = "OTHER"
        report = self.review()
        self.assertEqual(report["normal"]["first_close"]["withdrawn"], 1)
        self.assertEqual(report["normal"]["control"]["completed"], 1)
        self.event["through"] = self.sessions[205]["date"]
        with self.assertRaises(ValueError):
            self.review()
        self.event["through"] = self.sessions[199]["date"]
        later["from"] = self.sessions[199]["date"]
        with self.assertRaises(ValueError):
            self.review()

    def test_overlapping_warnings_count_a_single_offer_and_preserve_control(self):
        self.manifest["notices"].append(dict(self.event, id="overlap"))
        report = self.review()
        self.assertEqual(report["normal"]["first_close"]["withdrawn"], 1)
        self.assertEqual(report["normal"]["first_close"]["account"]["outcomes"]["issuer_notice"], 1)
        self.assertEqual(report["normal"]["second_close"]["net_difference"], 0)
        self.assertEqual(report, run(parser().parse_args([
            "review-notices", "--evidence", str(self.evidence), "--as-of", self.sessions[-1]["date"],
            "--notices", str(self.notices)])))
