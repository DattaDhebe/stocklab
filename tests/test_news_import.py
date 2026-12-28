"""Local article corrections, repeated captures and evidence replay."""

import hashlib
import json
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.news_import import import_news
from tests.test_evidence import fixture

URL = "https://example.org/story?ref=fiction"


class NewsImportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / "base.json"
        self.plan = self.root / "review.json"
        self.output = self.root / "out.json"
        self.prepare()

    def prepare(self, *profile):
        self.data = fixture(*profile, count=10)
        self.days = self.data["sessions"]
        self.ticker = self.data["listings"][0]["ticker"]
        self.base.write_text(json.dumps(self.data))
        self.story = {"ticker": self.ticker, "issuer": "CITY", "url": URL, "alias": "Café Group",
                      "published_at": self.days[0]["open"]}
        self.snapshots = []
        self.review = {"version": 1, "stories": [self.story], "snapshots": self.snapshots}

    def capture(self, i, title, score=None, *, atom=False):
        link = "https://EXAMPLE.org:443/story?ref=fiction#text"
        if atom:
            xml = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>{title}</title>'
                   f'<link href="{link}"/></entry></feed>')
        else:
            item = f"<item><link>{link}</link><title>{title}</title></item>"
            xml = f'<rss version="2.0"><channel>{item}{item}<item/></channel></rss>'
        path = self.root / f"feed{i}.xml"
        path.write_bytes(xml.encode())
        scores = [] if score is None else [{"url": URL, "ticker": self.ticker, "score": score}]
        sample = {"file": path.name, "sha256": hashlib.sha256(xml.encode()).hexdigest(),
                  "received_at": self.days[i]["close"], "reviewed_at": self.days[i]["decision"], "scores": scores}
        self.snapshots.append(sample)
        return sample

    def submit(self, fork=True):
        self.plan.write_text(json.dumps(self.review))
        return import_news(self.base, self.plan, self.output, fork_history=fork)

    def facts(self, i, ticker=None):
        view = load_evidence(self.output, date.fromisoformat(self.days[i]["date"]))
        return view.facts[ticker or self.ticker]["sentiment_7d"]

    def test_corrections_and_replays_keep_the_original_publication_across_venues(self):
        for profile in (("XTKS", "Asia/Tokyo", "JPY"), ("XLON", "Europe/London", "GBP"),
                        ("NSE", "Asia/Kolkata", "INR"), ("XNAS", "America/New_York", "USD")):
            with self.subTest(profile):
                self.prepare(*profile)
                self.output = self.root / (profile[0] + ".json")
                self.capture(0, "Other issuer")
                self.capture(1, "CAFE\u0301 Group results", .7)
                self.capture(2, "CAFE\u0301 Group results", atom=True)
                self.capture(3, "NewCafé Group results", atom=True)
                self.capture(4, "Café Grouping data")
                self.capture(5, "Café Group revised", -.1)
                with self.assertRaisesRegex(ValueError, "earlier decision"):
                    self.submit(False)
                self.assertFalse(self.output.exists())
                report = self.submit()
                self.assertTrue(report["written"])
                self.assertEqual(report["added"], 3)
                self.assertEqual(report["withdrawals"], 1)
                self.assertIsNone(self.facts(0))
                for i in (1, 2):
                    self.assertEqual(self.facts(i), {"count": 1, "mean": .7})
                for i in (3, 4, 7):
                    self.assertIsNone(self.facts(i))
                self.assertEqual(self.facts(5), {"count": 1, "mean": -.1})
                rows = json.loads(self.output.read_bytes())["sentiment"]
                self.assertEqual([r["revision"] for r in rows], [0, 1, 2])
                self.assertTrue(rows[1]["withdrawn"])
                self.assertEqual(len({r["id"] for r in rows}), 1)
                self.assertEqual(len({r["published_at"] for r in rows}), 1)
                for row, i in zip(rows, (1, 3, 5), strict=True):
                    when = datetime.fromisoformat(self.days[i]["decision"]).astimezone(UTC)
                    self.assertEqual(row["received_at"], when.isoformat())
                self.assertEqual(self.submit()["added"], 0)
                for value in ("example.org", "results", "feed1.xml", "fiction#text"):
                    self.assertNotIn(value, self.output.read_text() + json.dumps(report))

    def test_review_after_decision_does_not_change_earlier_picks(self):
        sample = self.capture(0, "Café Group report", -.5)
        sample["reviewed_at"] = self.days[1]["open"]
        self.submit()
        day = date.fromisoformat(self.days[0]["date"])
        self.assertEqual(load_evidence(self.base, day).input_id, load_evidence(self.output, day).input_id)
        self.assertEqual(self.facts(1)["mean"], -.5)
        self.capture(2, "Updated Café Group report", .5)
        self.output = self.root / "new.json"
        self.submit()
        self.assertEqual(self.facts(1)["mean"], -.5)
        self.assertEqual(self.facts(2)["mean"], .5)
        self.assertEqual(self.facts(2)["count"], 1)

    def test_same_url_can_change_issuer_without_moving_a_score(self):
        self.data["listings"].append(dict(self.data["listings"][0], ticker="XNAS:WEST", issuer="WEST"))
        self.base.write_text(json.dumps(self.data))
        self.review["stories"].append(dict(self.story, alias="West Ltd", ticker="XNAS:WEST", issuer="WEST"))
        self.capture(0, "Café Group update", .2)
        self.capture(1, "West Ltd update")["scores"].append({"url": URL, "ticker": "XNAS:WEST", "score": -.4})
        self.capture(2, "Café Group response", -.6)
        self.submit()
        self.assertEqual(self.facts(0)["mean"], .2)
        self.assertIsNone(self.facts(0, "XNAS:WEST"))
        self.assertIsNone(self.facts(1))
        self.assertEqual(self.facts(1, "XNAS:WEST")["mean"], -.4)
        self.assertEqual(self.facts(2)["mean"], -.6)
        self.assertIsNone(self.facts(2, "XNAS:WEST"))

    def test_feed_omission_does_not_withdraw_and_retry_detects_changed_content(self):
        self.capture(0, "Café Group update", .2)
        sample = self.capture(1, "unrelated")
        xml = b"<rss><channel/></rss>"
        (self.root / sample["file"]).write_bytes(xml)
        sample.update(sha256=hashlib.sha256(xml).hexdigest())
        self.submit()
        self.assertEqual(self.facts(1)["mean"], .2)
        self.snapshots[0]["scores"][0]["score"] = .8
        with self.assertRaisesRegex(ValueError, "different evidence"):
            self.submit()
        self.assertEqual(self.facts(1)["mean"], .2)

    def test_cli_extension_keeps_earlier_inputs_and_replays_the_full_plan(self):
        self.base.write_text(json.dumps(dict(self.data, sessions=self.days[:1], bars=self.data["bars"][:2])))
        self.capture(1, "Café Group update", .2)
        self.plan.write_text(json.dumps(self.review))
        args = parser().parse_args(["import-news", "--base", str(self.base), "--plan", str(self.plan),
                                    "--output", str(self.output)])
        self.assertEqual(run(args)["added"], 1)
        self.base, self.output = self.output, self.root / "next.json"
        self.capture(2, "Another company")
        self.assertEqual(self.submit(False)["added"], 1)
        self.assertEqual(len(json.loads(self.output.read_bytes())["sentiment"]), 2)
        self.snapshots[0]["scores"][0]["score"] = .5
        with self.assertRaises(ValueError):
            self.submit()

    def test_partial_replay_cannot_leave_the_previous_score_visible(self):
        self.capture(0, "Café Group update", .2)
        self.submit()
        self.base, self.output = self.output, self.root / "next.json"
        self.snapshots.clear()
        sample = self.capture(1, "Other company")
        other = "https://example.org/independent"
        self.review["stories"].append(dict(self.story, url=other))
        path = self.root / sample["file"]
        extra = f"<item><title>Café Group</title><link>{other}</link></item>"
        xml = path.read_bytes().replace(b"</channel>", extra.encode() + b"</channel>")
        path.write_bytes(xml)
        sample["sha256"] = hashlib.sha256(xml).hexdigest()
        sample["scores"].append({"url": other, "ticker": self.ticker, "score": .8})
        with self.assertRaisesRegex(ValueError, "entire history"):
            self.submit()
        self.assertFalse(self.output.exists())

    def test_source_mutation_after_parsing_aborts_before_link(self):
        from stock_pick_lab.stable_input import verify_snapshots

        sample = self.capture(0, "Café Group update", .2)

        def change_and_check(receipts):
            (self.root / sample["file"]).write_bytes(b"<rss><channel/></rss>")
            verify_snapshots(receipts)

        with (patch("stock_pick_lab.collection.verify_snapshots", side_effect=change_and_check),
              self.assertRaisesRegex(ValueError, "changed")):
            self.submit()
        self.assertFalse(self.output.exists())
