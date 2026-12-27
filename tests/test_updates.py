"""Point-in-time reporting on synthetic listings and disclosures."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.research import Market
from stock_pick_lab.updates import disclosure_updates
from tests.test_evidence import fixture


class DisclosureUpdatesTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "synthetic.json"
        self.prepare()

    def prepare(self, exchange="XNAS", zone="America/New_York", currency="USD"):
        self.data = fixture(exchange, zone, currency, count=4)
        self.ticker = self.data["listings"][0]["ticker"]
        self.days = self.data["sessions"]
        first = self.days[0]["close"]
        origin = {"issuer": "CITY", "ticker": self.ticker, "published_at": first, "received_at": first}
        self.filing = dict(origin, reviewed_at=first, period="quarter", currency=currency,
                           scope="group", basis="local", period_end="2024-12-31",
                           revenue=125, net_profit=15)
        self.prior = dict(self.filing, period_end="2023-12-31", revenue=100, net_profit=-10)
        self.data["filings"] = [self.prior, self.filing]
        self.item = dict(origin, id="private-event-id", score=.5)
        self.data["sentiment"] = [self.item]

    def market(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return load_evidence(self.path, date.fromisoformat(self.days[-1]["date"])).market()

    def updates(self, index=0, *, report_days=90, news_days=7, market=None):
        return disclosure_updates(market or self.market(), index, report_days=report_days,
                                  news_days=news_days)[self.ticker]

    def test_original_decision_even_for_rejected_listings_across_regions(self):
        for region in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                       ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(region=region):
                self.prepare(*region)
                known = self.days[1]["decision"]
                self.filing["reviewed_at"] = self.prior["reviewed_at"] = known
                self.item["received_at"] = known
                market = self.market()
                self.assertEqual(market.candidates(1)[0]["status"], "NO_TRADE")
                before = self.updates(market=market)
                self.assertIsNone(before["filing"])
                self.assertIsNone(before["news"])
                self.assertCountEqual(before["reasons"], ["filing_absent", "news_absent"])
                row = self.updates(1, market=market)
                self.assertEqual(row["filing"], market.at(1).facts[self.ticker]["filing"])
                self.assertEqual(row["filing_age_days"], 0)
                self.assertEqual(row["filing_signal"], 1)
                self.assertEqual(row["news_signal"], 1)
                self.assertEqual(row["news"], {"count": 1, "mean": .5, "known_at":
                                 datetime.fromisoformat(known).astimezone(UTC).isoformat()})
                self.assertEqual(row["reasons"], [])
                self.assertNotIn(self.item["id"], json.dumps(row))
                row["filing"]["basis"] = "changed"
                self.assertEqual(self.updates(1, market=market)["filing"]["basis"], "local")

    def test_review_age_local_dates_and_hard_period_age_limit(self):
        self.prepare("XTKS", "Asia/Tokyo", "JPY")
        midnight = datetime(2025, 1, 5, 0, 1, tzinfo=ZoneInfo("Asia/Tokyo")).isoformat()
        self.filing.update(published_at=midnight, received_at=midnight, reviewed_at=midnight)
        self.assertEqual(self.updates(1, report_days=1)["filing_age_days"], 1)
        self.assertIsNotNone(self.updates(1, report_days=1)["filing"])
        old = self.updates(2, report_days=1)
        self.assertEqual(old["filing_age_days"], 2)
        self.assertIsNone(old["filing"])
        self.assertIsNone(old["filing_signal"])
        self.assertIn("filing_old", old["reasons"])
        self.data["filings"] = [self.prior]
        self.assertIn("filing_old", self.updates(report_days=730)["reasons"])

    def test_late_corrections_do_not_backdate_or_splice_financials(self):
        prior = self.updates()
        self.data["filings"].append(dict(self.filing, reviewed_at=self.days[1]["decision"],
                                         revision=1, revenue=50, net_profit=-12))
        self.data["sentiment"].extend([dict(self.item), dict(self.item, revision=1, score=-.75,
                                                              received_at=self.days[1]["decision"])])
        market = self.market()
        self.assertEqual(self.updates(market=market), prior)
        current = self.updates(1, market=market)
        self.assertEqual(current["filing_signal"], -1)
        self.assertEqual(current["news_signal"], -1)
        self.assertEqual(current["news"]["count"], 1)
        self.assertEqual(current["news"]["mean"], -.75)
        correction = dict(self.filing, reviewed_at=self.days[2]["decision"], revision=2)
        del correction["net_profit"]
        self.data["filings"].append(correction)
        row = self.updates(2)
        self.assertIsNone(row["filing"]["net_profit_change_yoy"])
        self.assertIsNone(row["filing_signal"])
        self.assertIn("filing_not_comparable", row["reasons"])

    def test_prior_amendments_do_not_refresh_the_latest_period(self):
        late = self.days[2]["decision"]
        self.data["filings"].append(dict(self.prior, reviewed_at=late, revision=1, revenue=200))
        before = self.updates(1)
        self.assertEqual(before["filing_signal"], 1)
        after = self.updates(2)
        self.assertEqual(after["filing_signal"], 0)
        self.assertEqual(after["filing_age_days"], 2)
        self.assertEqual(after["filing"]["known_at"], before["filing"]["known_at"])
        self.assertEqual(after["filing"]["comparison_known_at"],
                         datetime.fromisoformat(late).astimezone(UTC).isoformat())
        self.assertIsNone(self.updates(2, report_days=1)["filing_signal"])
        self.prior["basis"] = "different"
        self.assertIsNone(self.updates(1)["filing_signal"])

    def test_conflicting_versions_do_not_fall_back_to_an_older_claim(self):
        self.data["filings"].append(dict(self.prior, revenue=85))
        row = self.updates()
        self.assertIn("filing_prior_conflict", row["reasons"])
        self.assertIsNone(row["filing_signal"])
        self.assertIsNotNone(row["filing"]["net_profit_margin"])
        self.data["filings"].append(dict(self.filing, revision=2, reviewed_at=self.days[1]["close"]))
        self.data["sentiment"].append(dict(self.item, score=-.5, received_at=self.days[1]["close"]))
        row = self.updates(1)
        self.assertIsNone(row["filing"])
        self.assertIsNone(row["news"])
        self.assertCountEqual(row["reasons"], ["filing_conflict", "news_conflict"])

    def test_news_publication_window_and_duplicate_receipts(self):
        end = datetime.fromisoformat(self.days[1]["decision"])
        at_limit = (end - timedelta(days=1)).isoformat()
        self.item.update(published_at=at_limit, received_at=end.isoformat())
        self.assertIsNone(self.updates(1, news_days=1)["news"])
        recent = dict(self.item, id="recent", published_at=(end - timedelta(hours=1)).isoformat(),
                      received_at=self.days[1]["close"])
        another = dict(recent, id="second", score=-.5)
        self.data["sentiment"].extend([recent, dict(recent, received_at=end.isoformat()), another,
                                        dict(self.item, score=0)])
        row = self.updates(1, news_days=1)
        self.assertEqual(row["news_signal"], 0)
        self.assertEqual(row["news"]["count"], 2)
        self.assertEqual(row["news"]["known_at"],
                         datetime.fromisoformat(self.days[1]["close"]).astimezone(UTC).isoformat())
        self.assertIsNone(self.updates(1, news_days=2)["news"])
        self.data["sentiment"].append(dict(recent, published_at=at_limit))
        self.assertIn("news_conflict", self.updates(1, news_days=1)["reasons"])

    def test_news_window_never_resurrects_a_replaced_revision(self):
        # A correction received today moves the original publication out of range.
        self.data["sentiment"].append(dict(self.item, received_at=self.days[1]["decision"],
                                            published_at="2024-12-01T22:00:00Z", revision=1))
        self.assertEqual(self.updates(0)["news_signal"], 1)
        self.assertIsNone(self.updates(1)["news"])
        self.assertEqual(self.updates(1, news_days=90)["news"]["count"], 1)
        self.data["sentiment"].append(dict(self.item, revision=3, received_at=self.days[2]["open"]))
        self.assertIn("news_conflict", self.updates(2)["reasons"])

    def test_later_review_cannot_hide_an_earlier_filing_receipt(self):
        self.filing.update(received_at=self.days[0]["decision"], reviewed_at=self.days[0]["decision"])
        original = self.updates()
        self.data["filings"].append(dict(self.filing, revision=1, received_at=self.days[0]["close"],
                                         reviewed_at=self.days[1]["decision"], revenue=70, net_profit=-30))
        self.assertEqual(self.updates(), original)
        result = self.updates(1)
        self.assertIn("filing_conflict", result["reasons"])
        self.assertIsNone(result["filing_signal"])
        self.assertIsNone(self.market().at(1).facts[self.ticker]["filing"])
        self.data["filings"].reverse()
        self.assertEqual(self.updates(1), result)

    def test_either_receipt_may_arrive_last_but_neither_may_regress(self):
        for role in ("received_at", "verification_received_at"):
            for group, reason in (("filings", "filing_conflict"), ("sentiment", "news_conflict")):
                with self.subTest(role=role, group=group):
                    self.prepare()
                    first, second = self.days[0]["decision"], self.days[1]["close"]
                    self.filing.update(received_at=first, verification_received_at=first, reviewed_at=first)
                    self.item.update(received_at=first, verification_received_at=first)
                    original = self.filing if group == "filings" else self.item
                    update = dict(original, revision=1, received_at=second, verification_received_at=second)
                    if group == "filings":
                        update["reviewed_at"] = self.days[1]["decision"]
                    self.data[group].append(update)
                    update[role] = self.days[0]["close"]
                    self.assertNotIn(reason, self.updates()["reasons"])
                    self.assertIn(reason, self.updates(1)["reasons"])
                    update[role] = first
                    self.assertNotIn(reason, self.updates(1)["reasons"])
                    update.pop("verification_received_at")
                    self.assertIn(reason, self.updates(1)["reasons"])

    def test_dual_receipts_defer_news_and_require_review_of_both_filing_inputs(self):
        for zone in (("NSE", "Asia/Kolkata", "INR"), ("XTKS", "Asia/Tokyo", "JPY"),
                     ("XLON", "Europe/London", "GBP"), ("XNAS", "America/New_York", "USD")):
            with self.subTest(zone=zone):
                self.prepare(*zone)
                self.data["sentiment"].clear()
                digest = self.market().at(0).input_id
                second = self.days[1]["decision"]
                self.item.update(verification_received_at=second)
                self.data["sentiment"].append(self.item)
                self.assertEqual(self.market().at(0).input_id, digest)
                self.assertIsNone(self.updates()["news"])
                news = self.updates(1)["news"]
                self.assertEqual(news["known_at"], datetime.fromisoformat(second).astimezone(UTC).isoformat())
                self.assertEqual(news["with_secondary_receipt"], 1)
                self.filing.update(verification_received_at=second)
                with self.assertRaises(ValueError):
                    self.market()
                self.filing["reviewed_at"] = second
                self.assertIsNone(self.updates()["filing"])
                self.assertEqual(self.updates(1)["filing"]["verification_received_at"], news["known_at"])
                self.item["verification_received_at"] = self.days[0]["open"]
                with self.assertRaises(ValueError):
                    self.market()

    def test_unrelated_historical_revisions_do_not_change_today_or_another_listing(self):
        current = self.updates()
        historic = dict(self.filing, period_end="2022-12-31", reviewed_at=self.days[1]["decision"])
        self.data["filings"].extend([historic, dict(historic, net_profit=200)])
        self.data["listings"].append(dict(self.data["listings"][0], ticker="XNAS:0003"))
        self.data["sentiment"].append(dict(self.item, ticker="XNAS:0003", score=-.1))
        rows = disclosure_updates(self.market(), 1, report_days=90, news_days=7)
        self.assertEqual(rows[self.ticker], {**current, "filing_age_days": 1})
        self.assertIsNone(rows["XNAS:0003"]["filing"])
        self.assertEqual(rows["XNAS:0003"]["news_signal"], -1)

    def test_issuer_mismatch_and_ambiguous_identity(self):
        self.item["issuer"] = self.filing["issuer"] = "OTHER"
        row = self.updates()
        self.assertIsNone(row["news"])
        self.assertIsNone(row["filing"])
        self.assertIn("issuer_conflict", row["reasons"])
        self.prepare()
        self.data["listings"].append(dict(self.data["listings"][0], issuer="OTHER",
                                          known_at=self.days[1]["close"]))
        self.assertEqual(self.updates()["filing_signal"], 1)
        row = self.updates(1)
        self.assertIsNone(row["news"])
        self.assertIsNone(row["filing"])
        self.assertIn("issuer_conflict", row["reasons"])

    def test_csv_never_invents_disclosures_or_future_listings(self):
        market = self.market()
        csv = Market(market.evidence.raw_bars, market.as_of, benchmark=market.benchmark)
        updates = self.updates(market=csv)
        self.assertEqual(updates["reasons"], ["disclosures_unavailable"])
        self.assertIsNone(updates["news_signal"])
        self.assertIsNone(updates["filing_signal"])
        other = dict(self.data["listings"][0], issuer="OTHER", ticker="XNAS:0003",
                     known_at=self.days[1]["close"])
        self.data["listings"].append(other)
        market = self.market()
        self.assertNotIn(other["ticker"], disclosure_updates(market, 0, report_days=1, news_days=1))
        self.assertIn(other["ticker"], disclosure_updates(market, 1, report_days=1, news_days=1))

    def test_bounds_and_integer_validation(self):
        market = self.market()
        self.updates(0, report_days=730, news_days=90, market=market)
        for index, days, news in ((-1, 1, 1), (4, 1, 1), (True, 1, 1), (0, 0, 1), (0, 731, 1),
                                  (0, 1.0, 1), (0, True, 1), (0, 1, 0), (0, 1, 91), (0, 1, False)):
            with self.subTest(index=index, days=days, news=news), self.assertRaises(ValueError):
                self.updates(index, report_days=days, news_days=news, market=market)
