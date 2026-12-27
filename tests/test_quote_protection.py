"""A prior daily rule and two independent prints are different clocks."""

import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.quotes import review_quotes
from tests.test_evidence import fixture
from tests.test_quotes import reports


class QuoteProtectionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "quotes.json"
        self.data = fixture(count=254)
        self.previous, self.session = self.data["sessions"][-2:]
        self.close = datetime.fromisoformat(self.session["close"])
        # Supply a decreasing final close. The trend rule is an exit, even
        # though this listing is unsuitable for a new entry.
        self.data["bars"][-4].update(open=100, high=101, low=99, close=100)
        self.previous.update(calendar_known_at=self.previous["open"], calendar_expires_at=self.at(5, 1))
        self.session["actions_reviewed_at"] = self.at(4)
        self.request = reports()
        self.request.update(session=self.session["date"], compared_at=self.at(5))
        for side in ("primary", "secondary"):
            report = self.request[side]
            report.update(reported_at=self.at(3))
            report["quotes"][0].update(event_at=self.at(0), received_at=self.at(1))
        self.terms = {"signal_date": self.previous["date"], "input_id": self.reference(),
                      "observed_at": self.previous["decision"], "stop": 95, "target": 105, "pending": None}
        self.request["listings"][0]["protection"] = self.terms

    def at(self, seconds, micros=0):
        return (self.close + timedelta(seconds=seconds, microseconds=micros)).isoformat()

    def reference(self):
        return Evidence(_Manifest(self.data), date.fromisoformat(self.previous["date"]), None).input_id

    def review(self):
        inputs = Evidence(_Manifest(self.data), date.fromisoformat(self.session["date"]), None)
        self.path.write_text(json.dumps(self.request), encoding="utf-8")
        result = review_quotes(inputs.market(), self.path)
        self.assertFalse(result["trading_authority"])
        self.assertFalse(result["replaces_prices"])
        json.dumps(result, allow_nan=False)
        return result["rows"][0]["protection"]

    def prices(self, primary, secondary):
        self.request["primary"]["quotes"][0]["price"] = primary
        self.request["secondary"]["quotes"][0]["price"] = secondary

    def test_trend_uses_its_own_expiry_including_exact_tie(self):
        result = self.review()
        self.assertEqual((result["trigger"], result["trend_exit"]), ("trend", True))
        # Today's calendar still admits both prints. The earlier review
        # expires a microsecond later, even though the pair remains fresh.
        self.request["compared_at"] = self.at(5, 1)
        result = self.review()
        self.assertEqual(result["trend_reason"], "reference_calendar_expired")
        self.assertEqual(result["status"], "withheld")
        self.assertIsNone(result["trigger"])
        self.assertIsNone(result["trend_exit"])
        for value, trigger in ((95, "stop"), (105, "target")):
            self.prices(value, value)
            self.assertEqual(self.review()["trigger"], trigger)

    def test_pending_outlasts_quotes_and_does_not_change_to_a_different_trigger(self):
        self.terms.update(pending="stop")
        self.prices(107, 107)
        self.assertEqual(self.review()["trigger"], "stop")
        self.request["compared_at"] = self.at(91)
        result = self.review()
        self.assertEqual((result["status"], result["trigger"]), ("pending", "stop"))
        self.assertEqual(result["quote_reason"], "quote_withheld")
        self.terms["pending"] = None
        self.assertIsNone(self.review()["trigger"])

    def test_fresh_quotes_must_agree_and_both_event_times_must_be_known(self):
        for a, b, reason in ((94, 96, "quote_discrepancy"), (104, 105, "trigger_disagreement")):
            self.prices(a, b)
            result = self.review()
            self.assertIsNone(result["trigger"])
            self.assertEqual(result["quote_reason"], reason)
        self.prices(105, 105)
        self.request["secondary"]["quotes"][0].pop("event_at")
        result = self.review()
        self.assertIsNone(result["trigger"])
        self.assertEqual(result["quote_reason"], "event_unknown")

    def test_prior_reference_changed_or_missing_calendar_withholds_trend_only(self):
        # Even a changed venue rate would describe a different input snapshot.
        self.data["cost_bps"] += 1
        result = self.review()
        self.assertEqual(result["trend_reason"], "reference_changed")
        self.assertIsNone(result["trigger"])
        del self.previous["calendar_known_at"], self.previous["calendar_expires_at"]
        self.terms["input_id"] = self.reference()
        self.assertEqual(self.review()["trend_reason"], "reference_calendar_unknown")
        self.prices(94, 94)
        self.assertEqual(self.review()["trigger"], "stop")

    def test_revisions_affect_the_trend_at_receipt_never_before_or_by_retraining(self):
        change = dict(self.data["bars"][-4], received_at=self.at(5, 1), revision=1,
                      open=135, low=130, high=136, close=135)
        self.data["bars"].append(change)
        self.assertEqual(self.review()["trigger"], "trend")
        change["received_at"] = self.at(5)
        result = self.review()
        self.assertEqual(result["trend_reason"], "reference_changed")
        self.assertIsNone(result["trigger"])
        self.prices(106, 106)
        self.assertEqual(self.review()["trigger"], "target")

    def test_listing_conflict_arriving_between_print_and_comparison_blocks_new_protection(self):
        self.prices(95, 95)
        new = dict(self.data["listings"][0], issuer="NEW", known_at=self.at(5, 1))
        self.data["listings"].append(new)
        self.assertEqual(self.review()["trigger"], "stop")
        new["known_at"] = self.at(5)
        self.assertIsNone(self.review()["trigger"])

    def test_known_split_uses_exact_level_ratios_and_never_reuses_the_old_trend(self):
        split = {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split", "numerator": 3,
                 "denominator": 1, "known_at": self.previous["decision"], "ex_date": self.session["date"]}
        self.data["actions"].append(split)
        self.prices(33, 33)
        result = self.review()
        self.assertEqual(result["trend_reason"], "reference_changed")
        self.assertEqual(result["effective_stop"], "95/3")
        self.assertIsNone(result["trigger"])
        self.prices(35, 35)
        self.assertEqual(self.review()["trigger"], "target")
        self.prices(31, 31)
        self.assertEqual(self.review()["trigger"], "stop")
        split["known_at"] = self.session["open"]
        self.assertIsNone(self.review()["trigger"])

    def test_dividend_requires_settlement_review_and_uses_raw_quote_units(self):
        dividend = {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": 2.5,
                    "known_at": self.previous["decision"], "ex_date": self.session["date"],
                    "pay_date": self.session["date"], "settled_at": self.at(1),
                    "settlement_reviewed_at": self.at(5, 1)}
        self.data["actions"].append(dividend)
        self.prices(103, 103)
        self.assertEqual(self.review()["level_reason"], "dividend_unavailable")
        dividend["settlement_reviewed_at"] = self.at(5)
        result = self.review()
        self.assertEqual(result["effective_target"], "205/2")
        self.assertEqual(result["trigger"], "target")
        self.assertIsNone(result["trend_exit"])

    def test_clear_requires_known_no_exit_and_ignores_todays_daily_close(self):
        self.data["bars"][-4].update(open=125, high=126, low=124, close=125)
        self.terms["input_id"] = self.reference()
        self.data["bars"][-2].update(open=90, high=91, low=89, close=90)
        result = self.review()
        self.assertEqual(result["status"], "clear")
        self.assertIsNone(result["trigger"])
        self.assertIs(result["trend_exit"], False)

    def test_action_inventory_must_be_available_and_prior_history_must_be_complete(self):
        self.prices(94, 94)
        self.session["actions_reviewed_at"] = self.at(5, 1)
        self.assertIsNone(self.review()["trigger"])
        self.session["actions_reviewed_at"] = self.at(5)
        self.assertEqual(self.review()["trigger"], "stop")
        self.prices(100, 100)
        del self.data["bars"][2]
        self.terms["input_id"] = self.reference()
        self.assertEqual(self.review()["trend_reason"], "trend_unavailable")
        self.assertIsNone(self.review()["trigger"])

    def test_earlier_reference_and_malformed_or_future_terms_cannot_create_a_trigger(self):
        self.terms["signal_date"] = self.data["sessions"][-3]["date"]
        self.assertIsNone(self.review()["trigger"])
        self.terms["signal_date"] = self.previous["date"]
        original = deepcopy(self.terms)
        for field, value in (("stop", True), ("target", 95), ("stop", -1), ("pending", "trend"),
                             ("observed_at", self.at(6)), ("observed_at", self.previous["close"]),
                             ("input_id", "other"), ("entry_deadline", self.at(30))):
            self.request["listings"][0]["protection"] = {**original, field: value}
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.review()
