"""Fictional publication, verification and review clocks around one decision."""

import unittest
from datetime import UTC, date, datetime

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.updates import disclosure_updates
from tests.test_evidence import fixture


class IssuerTimeTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture("NSE", "Asia/Kolkata", "INR", count=2)
        first, second = self.data["sessions"]
        self.ticker = self.data["listings"][0]["ticker"]
        self.end = date.fromisoformat(second["date"])
        self.prefix = datetime.fromisoformat(first["decision"]).astimezone(UTC).isoformat()[:-6]
        first["decision"] = self.prefix + ".123456Z"
        self.empty_id = self.market().at(0).input_id
        fields = {"ticker": self.ticker, "issuer": "CITY", "published_at": first["open"],
                  "received_at": first["close"], "verification_received_at": first["close"]}
        self.news = dict(fields, id="item", score=.5)
        self.filing = dict(fields, reviewed_at=self.prefix + ".123456000Z", period_end="2024-12-31",
                           period="quarter", currency="INR", basis="local", scope="group", revenue=20)
        self.data.update(sentiment=[self.news], filings=[self.filing])

    def market(self):
        return Evidence(_Manifest(self.data), self.end, None).market()

    def updates(self, market, index):
        return disclosure_updates(market, index, report_days=90, news_days=7)[self.ticker]

    def test_later_of_two_receipts_and_filing_review_controls_visibility(self):
        for later, earlier in (("received_at", "verification_received_at"),
                               ("verification_received_at", "received_at")):
            with self.subTest(last_receipt=later):
                for item in (self.news, self.filing):
                    item[earlier] = self.data["sessions"][0]["close"]
                    item[later] = self.prefix + ".123456000Z"
                self.filing["reviewed_at"] = self.prefix + ".123456000+00:00"
                exact = self.market()
                report = self.updates(exact, 0)
                for name in ("filing", "news"):
                    self.assertEqual(report[name]["known_at"], exact.at(0).cutoff.isoformat())
                self.assertEqual(report["news"]["with_secondary_receipt"], 1)
                self.assertEqual(exact.at(0).facts[self.ticker]["sentiment_7d"]["mean"], .5)
                for item in (self.news, self.filing):
                    item[later] = self.prefix + ".123457000Z"
                with self.assertRaises(ValueError):  # The review now precedes a required receipt.
                    self.market()
                self.filing["reviewed_at"] = self.prefix + ".123457000Z"
                delayed = self.market()
                self.assertEqual(delayed.at(0).input_id, self.empty_id)
                self.assertIsNone(delayed.at(0).facts[self.ticker]["sentiment_7d"])
                for name in ("filing", "news"):
                    self.assertIsNone(self.updates(delayed, 0)[name])
                    self.assertEqual(self.updates(delayed, 1)[name]["known_at"], self.prefix + ".123457+00:00")

    def test_unrepresentable_instant_or_invalid_offset_is_never_normalized_into_the_prefix(self):
        for item in (self.news, self.filing):
            for field in ("published_at", "received_at", "verification_received_at", "reviewed_at"):
                if field not in item:
                    continue
                original = item[field]
                for suffix in (".123456001Z", ".123456+05:60"):
                    item[field] = self.prefix + suffix
                    with self.subTest(field=field, suffix=suffix), self.assertRaisesRegex(ValueError, "timestamp"):
                        self.market()
                item[field] = original
