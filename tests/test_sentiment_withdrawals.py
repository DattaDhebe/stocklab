"""Article corrections remove a score prospectively and preserve the first receipt."""

import unittest
from datetime import date

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.reactions import review_reactions
from stock_pick_lab.updates import disclosure_updates
from tests.test_evidence import fixture


class SentimentWithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=12)
        self.days = self.data["sessions"]
        self.ticker = self.data["listings"][0]["ticker"]
        self.story = {"ticker": self.ticker, "issuer": "CITY", "id": "edition",
                      "published_at": self.days[2]["close"]}
        self.first = dict(self.story, score=-1, received_at=self.days[2]["decision"])
        self.withdrawal = dict(self.story, withdrawn=True, revision=1, received_at=self.days[3]["decision"])
        self.data["sentiment"] = [self.first, self.withdrawal]

    def market(self):
        end = date.fromisoformat(self.data["sessions"][-1]["date"])
        return Evidence(_Manifest(self.data), end, None).market()

    def updates(self, index):
        return disclosure_updates(self.market(), index, report_days=90, news_days=7)[self.ticker]

    def test_last_receipt_controls_withdrawal_and_a_later_score_can_restore_it(self):
        self.first["verification_received_at"] = self.days[2]["close"]
        self.withdrawal["verification_received_at"] = self.days[4]["decision"]
        self.data["sentiment"] = [self.first]
        before = self.market()
        restored = dict(self.first, revision=2, score=.25, received_at=self.days[5]["open"],
                        verification_received_at=self.days[5]["close"])
        self.data["sentiment"].extend([restored, self.withdrawal, dict(self.withdrawal)])
        after = self.market()
        self.assertEqual(before.at(3).input_id, after.at(3).input_id)
        self.assertNotEqual(before.at(4).input_id, after.at(4).input_id)
        self.assertEqual(self.updates(3)["news_signal"], -1)
        self.assertIn("news_absent", self.updates(4)["reasons"])
        self.assertIsNone(after.at(4).facts[self.ticker]["sentiment_7d"])
        self.assertEqual(after.at(5).facts[self.ticker]["sentiment_7d"], {"count": 1, "mean": .25})

    def test_other_news_keeps_its_score_and_receipt(self):
        self.data["sentiment"].append(dict(self.first, id="other", score=.5))
        before, after = self.updates(2)["news"], self.updates(3)["news"]
        self.assertEqual(before["count"], 2)
        self.assertEqual(after, {"count": 1, "mean": .5, "known_at": before["known_at"]})

    def test_only_an_explicit_unscored_later_revision_can_withdraw(self):
        for fields in ({"revision": 0}, {"score": 0}, {"score": None}, {"withdrawn": 1},
                       {"withdrawn": False}, {"withdrawn": None}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.data["sentiment"] = [self.first, dict(self.withdrawal, **fields)]
                self.market()

    def test_disputes_are_never_resolved_by_dropping_a_story(self):
        competing = dict(self.first, revision=1, received_at=self.days[3]["open"])
        for stories in ([self.withdrawal], [self.first, dict(self.withdrawal, revision=2)],
                        [self.first, dict(self.withdrawal, received_at=self.first["received_at"])],
                        [self.first, self.withdrawal, competing],
                        [self.first, self.withdrawal, dict(self.first, issuer="OTHER")],
                        [dict(self.first, verification_received_at=self.first["received_at"]), self.withdrawal]):
            with self.subTest(stories=stories):
                self.data["sentiment"] = [*stories, dict(self.first, id="other")]
                self.assertIn("news_conflict", self.updates(3)["reasons"])

    def test_document_dispute_still_invalidates_a_withdrawal(self):
        self.withdrawal.update(publication_id="notice", document_id="doc", sha256="a" * 64,
                               verification_received_at=self.withdrawal["received_at"])
        receipt = {key: self.withdrawal[key] for key in ("document_id", "sha256", "received_at")}
        self.data["filing_documents"] = [receipt, dict(receipt, received_at=self.days[4]["close"], sha256="b" * 64)]
        self.data["filing_notices"] = [{key: self.withdrawal[key] for key in (
            "ticker", "issuer", "published_at", "publication_id", "document_id", "received_at")}]
        self.assertIn("news_absent", self.updates(3)["reasons"])
        self.assertIn("news_conflict", self.updates(4)["reasons"])

    def test_reaction_still_counts_the_first_observation_once(self):
        report = review_reactions(self.market(), detail_limit=10)
        self.assertEqual(report["claims"]["visible_rows"], 2)
        for clock in ("available", "publication"):
            news = report[clock]["sentiment"]
            self.assertEqual(news["reports"], 1)
            self.assertEqual(news["details"][0]["start"], self.days[3]["date"])

    def test_picks_show_a_lost_signal_without_claiming_new_support(self):
        self.data = fixture(count=205)
        prior, current = self.data["sessions"][-2:]
        self.data["sentiment"] = [
            dict(self.first, received_at=prior["decision"], published_at=prior["close"]),
            dict(self.withdrawal, received_at=current["decision"], published_at=prior["close"]),
        ]
        market = self.market()
        pick, = pick_stocks(market, ticker=self.ticker)["matches"]
        self.assertEqual(pick["lost_signals"], ["news"])
        self.assertFalse(pick["news_updated"])
        self.assertEqual(pick_stocks(market, ticker=self.ticker, updated="news")["matches"], [])
