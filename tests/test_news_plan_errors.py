"""Bad news plans must fail before any candidate evidence is written."""

import hashlib
import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.news_import import import_news
from tests.test_evidence import fixture

URL = "https://example.org/story"
SAME_STORY = "HTTPS://EXAMPLE.org:443/story#update"
TICKER = "XNAS:007.A"
HEADLINE = "City Group announces results"
RECEIPT = "2025-01-06T15:00:00Z"


class NewsPlanErrorTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.base = root / "base.json"
        self.base.write_text(json.dumps(fixture(count=4)), encoding="utf-8")
        self.output = root / "candidate.json"
        self.path = root / "inbox" / "plan.json"
        self.path.parent.mkdir()
        self.story = {"url": URL, "ticker": TICKER, "issuer": "CITY", "alias": "City Group",
                      "published_at": "2025-01-06T14:00:00Z"}
        self.snapshot = self.feed("one.xml", RECEIPT, HEADLINE)
        self.plan = {"version": 1, "stories": [self.story], "snapshots": [self.snapshot]}

    def feed(self, name, stamp, title, correction=None):
        items = f"<item><title>{title}</title><link>{URL}</link></item>"
        if correction:
            items += f"<item><title>{correction}</title><link>{SAME_STORY}</link></item>"
        content = f'<rss version="2.0"><channel>{items}</channel></rss>'.encode()
        (self.path.parent / name).write_bytes(content)
        return {"file": name, "sha256": hashlib.sha256(content).hexdigest(),
                "received_at": stamp, "reviewed_at": stamp,
                "scores": [{"url": URL, "ticker": TICKER, "score": 0.5}]}

    def reject(self, plan, *, padding=0):
        self.path.write_bytes(json.dumps(plan).encode() + b" " * padding)
        before = self.base.read_bytes()
        with self.assertRaises(ValueError):
            import_news(self.base, self.path, self.output, fork_history=True)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.base.read_bytes(), before)

    def test_control_accepts_review_at_receipt(self):
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        report = import_news(self.base, self.path, self.output, fork_history=True)
        self.assertIsInstance(report, dict)
        self.assertTrue(self.output.is_file())

    def test_closed_schema_at_every_level(self):
        for level in ("plan", "story", "snapshot", "score"):
            plan = deepcopy(self.plan)
            snapshot = plan["snapshots"][0]
            row = {"plan": plan, "story": plan["stories"][0], "snapshot": snapshot,
                   "score": snapshot["scores"][0]}[level]
            row["extra"] = "unexpected"
            with self.subTest(level=level):
                self.reject(plan)
        for version in (True, 1.0, "1", 2):
            with self.subTest(version=repr(version)):
                self.reject(dict(self.plan, version=version))

    def test_checksum_is_exact_and_files_are_plan_relative(self):
        source = self.path.parent / "one.xml"
        (self.path.parent.parent / "one.xml").write_bytes(source.read_bytes())
        for field, value in (("sha256", "0" * 64), ("sha256", self.snapshot["sha256"].upper()),
                             ("file", str(source)), ("file", "../one.xml"), ("file", r"..\one.xml")):
            with self.subTest(field=field, value=value):
                self.reject(dict(self.plan, snapshots=[dict(self.snapshot, **{field: value})]))

    def test_ticker_must_be_canonical_and_issuer_known_at_review(self):
        self.reject(dict(self.plan, stories=[dict(self.story, issuer="OTHER")]))
        for ticker in ("xnas:007.a", "007.A", "XNAS:007.A "):
            plan = deepcopy(self.plan)
            plan["stories"][0]["ticker"] = plan["snapshots"][0]["scores"][0]["ticker"] = ticker
            with self.subTest(ticker=ticker):
                self.reject(plan)
        data = fixture(count=4)
        data["listings"][0]["known_at"] = "2025-01-06T15:00:01Z"
        self.base.write_text(json.dumps(data), encoding="utf-8")
        self.reject(self.plan)

    def test_story_and_score_keys_are_unique_after_url_normalization(self):
        self.reject(dict(self.plan, stories=[self.story, dict(self.story, url=SAME_STORY)]))
        score = self.snapshot["scores"][0]
        self.snapshot["scores"].append(dict(score, url=SAME_STORY))
        self.reject(self.plan)

    def test_invalid_clocks_and_impossible_receipt_order(self):
        for field, value in (("published_at", "2025-01-06T14:00:00"),
                             ("received_at", "2025-01-06T14:00:00+02:60"),
                             ("reviewed_at", "2025-01-06X15:00:00Z"),
                             ("published_at", "2025-01-06T15:00:01Z"),
                             ("reviewed_at", "2025-01-06T14:59:59Z")):
            plan = deepcopy(self.plan)
            plan["stories" if field == "published_at" else "snapshots"][0][field] = value
            with self.subTest(field=field, value=value):
                self.reject(plan)

    def test_conflicting_headlines_for_one_mapped_url(self):
        conflict = self.feed("conflict.xml", RECEIPT, HEADLINE, "City Group revises results")
        self.reject(dict(self.plan, snapshots=[conflict]))

    def test_only_new_matching_headlines_can_receive_scores(self):
        unmatched = self.feed("unrelated.xml", RECEIPT, "Other Group announces results")
        self.reject(dict(self.plan, snapshots=[unmatched]))
        score = self.snapshot["scores"][0]
        extra = dict(self.snapshot, scores=[score, dict(score, url=URL + "?edition=late")])
        self.reject(dict(self.plan, snapshots=[extra]))
        self.reject(dict(self.plan, snapshots=[dict(self.snapshot, scores=[])]))
        later = self.feed("next.xml", "2025-01-06T15:01:00Z", HEADLINE)
        later["scores"][0]["score"] = -0.5
        self.reject(dict(self.plan, snapshots=[self.snapshot, later]))

    def test_score_must_be_a_number_in_range(self):
        for value in (True, False, "0.5", None, [], {}, -1.0001, 1.0001):
            self.snapshot["scores"][0]["score"] = value
            with self.subTest(value=value):
                self.reject(self.plan)

    def test_maximum_snapshot_count_and_plan_size(self):
        start = datetime.fromisoformat(RECEIPT)
        snapshots = [self.feed(f"feed{i}.xml", (start + timedelta(minutes=i)).isoformat(),
                               f"City Group update {i}") for i in range(65)]
        self.reject(dict(self.plan, snapshots=snapshots))
        self.reject(self.plan, padding=1024 * 1024 + 1 - len(json.dumps(self.plan).encode()))
