"""Conflicting fictional issuer reports as seen at each decision."""

import unittest
from datetime import UTC, datetime, timedelta

from stock_pick_lab.picks import pick_stocks
from tests import test_quotes, test_updates
from tests.test_evidence import fixture


class DisclosureConflictTests(unittest.TestCase):
    def setUp(self):
        self.case = test_updates.DisclosureUpdatesTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_news_owner_dispute_waits_for_both_receipts_and_survives_later_revisions(self):
        case = self.case
        for venue in (("XNAS", "America/New_York", "USD"), ("NSE", "Asia/Kolkata", "INR"),
                      ("XLON", "Europe/London", "GBP"), ("XTKS", "Asia/Tokyo", "JPY")):
            with self.subTest(venue=venue):
                case.prepare(*venue)
                cutoff = datetime.fromisoformat(case.days[0]["decision"]).astimezone(UTC).isoformat()[:-6]
                original = case.market().at(0).input_id
                disputed = dict(case.item, score=-.7, issuer="FOREIGN", revision=1,
                                verification_received_at=cutoff + ".000001000Z")
                case.data["sentiment"].extend([disputed, dict(case.item, revision=1,
                                                               received_at=case.days[1]["close"])])
                self.assertEqual(case.market().at(0).input_id, original)
                self.assertEqual(case.updates(0)["news_signal"], 1)
                for _ in range(2):
                    case.data["sentiment"].reverse()
                    result = case.updates(1)
                    self.assertIsNone(result["news_signal"])
                    self.assertIn("news_conflict", result["reasons"])
                    self.assertIn("issuer_conflict", result["reasons"])
                    self.assertIsNone(case.market().at(1).facts[case.ticker]["sentiment_7d"])
                disputed["verification_received_at"] = cutoff + ".000000000Z"
                self.assertIsNone(case.updates(0)["news"])
                disputed["verification_received_at"] = cutoff + ".000000001Z"
                with self.assertRaisesRegex(ValueError, "timestamp"):
                    case.market()

    def test_prior_dispute_only_removes_growth_and_current_dispute_has_no_fallback(self):
        case = self.case
        first = case.market().at(0)
        for index, item in enumerate((case.prior, case.filing), 1):
            case.data["filings"].append(dict(item, issuer="FOREIGN", revision=1, revenue=75,
                                              reviewed_at=case.days[index]["decision"]))
        self.assertEqual(case.market().at(0).input_id, first.input_id)
        self.assertEqual(case.updates(0)["filing_signal"], 1)
        for _ in range(2):
            case.data["filings"].reverse()
            result = case.updates(1)
            self.assertIn("filing_prior_conflict", result["reasons"])
            self.assertIsNone(result["filing_signal"])
            self.assertEqual(result["filing"]["net_profit_margin"], .12)
            for metric in ("net_profit_change_yoy", "revenue_growth_yoy"):
                self.assertIsNone(case.market().at(1).facts[case.ticker]["filing"][metric])
            self.assertIn("filing_conflict", case.updates(2)["reasons"])
            self.assertIsNone(case.market().at(2).facts[case.ticker]["filing"])
            self.assertEqual(case.updates(2)["news_signal"], 1)

    def test_disputed_reports_cannot_vote_in_a_stock_comparison(self):
        case = self.case
        case.data = fixture(count=205)
        case.days = case.data["sessions"]
        first, later = (day["close"] for day in case.days[-2:])
        terms = {"published_at": first, "received_at": first}
        current = dict(case.filing, period_end="2025-09-30", reviewed_at=first, **terms)
        prior = dict(case.prior, period_end="2024-09-30", reviewed_at=first, **terms)
        news = dict(case.item, **terms)
        case.data["sentiment"] = [news, dict(news, issuer="OTHER", received_at=later)]
        case.data["filings"] = [current, prior, dict(prior, issuer="OTHER", reviewed_at=later)]
        row, = pick_stocks(case.market(), ticker=case.ticker, basis="reports", compare_sessions=1)["matches"]
        self.assertEqual(row["previous"]["direction"], "rise")
        self.assertEqual(row["current"]["direction"], "unavailable")
        self.assertEqual(row["current"]["evidence_count"], 0)

    def test_distinct_historical_owner_and_other_ticker_do_not_cancel_valid_claims(self):
        case = self.case
        case.data["sentiment"].extend([dict(case.item, id="other", issuer="OLD", score=-1),
                                        dict(case.item, ticker="XNAS:OTHER", issuer="OTHER", score=-1)])
        case.data["filings"].append(dict(case.filing, issuer="OLD", period_end="2020-12-31"))
        self.assertEqual(case.updates()["news_signal"], 1)
        self.assertEqual(case.updates()["filing_signal"], 1)
        self.assertEqual(case.market().at(0).facts[case.ticker]["sentiment_7d"]["count"], 1)

    def test_ambiguous_listing_never_exposes_the_first_issuers_facts(self):
        case = self.case
        case.data["listings"].append(dict(case.data["listings"][0], issuer="OTHER",
                                          known_at=case.days[1]["decision"]))
        for _ in range(2):
            self.assertEqual(case.updates(0)["filing_signal"], 1)
            self.assertEqual(case.market().at(1).facts[case.ticker], {"filing": None, "sentiment_7d": None})
            case.data["listings"].reverse()

    def test_only_in_window_disputes_suppress_the_trailing_average(self):
        case = self.case
        boundary = datetime.fromisoformat(case.days[0]["decision"]) - timedelta(days=7)
        old = dict(case.item, id="old", published_at=boundary.isoformat())
        conflict = dict(old, score=-1)
        case.data["sentiment"].extend([old, conflict])
        for micros, expected in ((0, .5), (1, None)):
            conflict["published_at"] = (boundary + timedelta(microseconds=micros)).isoformat()
            facts = case.market().at(0).facts[case.ticker]["sentiment_7d"]
            news = case.updates()["news"]
            self.assertEqual(facts and facts["mean"], expected)
            self.assertEqual(news and news["mean"], expected)

    def test_quote_receipt_must_not_round_into_report_or_displace_a_duplicate(self):
        quote = test_quotes.QuoteTests()
        self.addCleanup(quote.doCleanups)
        quote.setUp()
        book = test_quotes.reports()
        primary = book["primary"]
        row, = primary["quotes"]
        stamp = primary["reported_at"][:-6]
        row["received_at"] = stamp + ".000000000Z"
        self.assertEqual(quote.review(book)["status"], "within_tolerance")
        row["received_at"] = stamp + ".000000001Z"
        with self.assertRaises(ValueError):
            quote.review(book)
        row["received_at"] = stamp + ".000001000Z"
        quote.withheld(book, "primary_receipt_after_report")
        primary["quotes"].append(dict(row, issuer="OTHER", received_at=primary["reported_at"]))
        quote.withheld(book, "primary_duplicate")
