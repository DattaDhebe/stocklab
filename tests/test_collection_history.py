"""An incremental import cannot change an earlier stock's entry review."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import _FIELDS
from stock_pick_lab.picks import pick_stocks
from tests.test_entry_reviews import market, review, shift, signal, tape


class EntryReviewHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base, self.batch, self.output = (Path(folder.name) / name for name in ("base", "batch", "output"))

    def prepare(self, original, incoming):
        self.base.write_text(json.dumps(original), encoding="utf-8")
        self.batch.write_text(json.dumps(incoming), encoding="utf-8")

    def test_new_claim_cannot_change_a_prior_strict_screen_even_if_expired_or_superseded(self):
        for profile in (("XNAS", "America/New_York", "USD", 1, 1), ("XLON", "Europe/London", "GBP", .01, 1),
                        ("NSE", "Asia/Kolkata", "INR", 1, 1), ("XTKS", "Asia/Tokyo", "JPY", 1, 100)):
            for conflict in (False, True):
                with self.subTest(venue=profile[0], conflict=conflict):
                    original = tape(*profile)
                    if conflict:
                        review(original, index=-3)
                    review(original)
                    amended = deepcopy(original)
                    row = review(amended, index=-3, complete=not conflict)
                    # The next review restores coverage, leaving only the separate receipt ID changed.
                    self.assertEqual(market(original, -1).evidence.input_id, market(amended, -1).evidence.input_id)
                    self.assertEqual(signal(original)["status"], signal(amended)["status"])
                    self.assertNotEqual(signal(original)["review_id"], signal(amended)["review_id"])
                    for data, picks in ((original, int(conflict)), (amended, int(not conflict))):
                        result = pick_stocks(market(data, -3), require_entry_review=True)
                        self.assertEqual(len(result["matches"]), picks)
                    profile_only = {k: v for k, v in original.items() if k not in _FIELDS}
                    self.prepare(original, dict(profile_only, entry_reviews=[row]))
                    output = self.output.with_name(f"{profile[0]}-{conflict}")
                    with self.assertRaisesRegex(ValueError, "earlier decision"):
                        extend_evidence(self.base, self.batch, output)
                    self.assertFalse(output.exists())

    def test_review_at_the_base_cutoff_is_already_visible(self):
        batch = tape()
        original = dict(batch, sessions=batch["sessions"][:-1], bars=batch["bars"][:-2])
        review(batch)
        self.prepare(original, batch)
        with self.assertRaisesRegex(ValueError, "earlier decision"):
            extend_evidence(self.base, self.batch, self.output)
        self.assertFalse(self.output.exists())

    def test_earlier_receipt_with_later_review_and_equivalent_retries_remain_valid(self):
        original = tape()
        review(original, index=-3)
        batch = deepcopy(original)
        for field in ("received_at", "reviewed_at", "expires_at", "source_expires_at", "basis_expires_at"):
            batch["entry_reviews"][0][field] = shift(batch["entry_reviews"][0][field])
        later = review(batch, reviewed_at=shift(original["sessions"][-1]["decision"], microseconds=1))
        batch["entry_reviews"].append(dict(later))
        self.prepare(original, batch)
        report = extend_evidence(self.base, self.batch, self.output)
        self.assertEqual(report["groups"]["entry_reviews"], {"received": 3, "new": 1, "repeated": 2})
        saved = self.output.read_bytes()
        after = json.loads(saved)
        self.assertEqual(after["entry_reviews"], [original["entry_reviews"][0], later])
        self.assertEqual(signal(original, index=-3), signal(after, index=-3))
        self.assertEqual(signal(original), signal(after))
        self.assertEqual(extend_evidence(self.output, self.batch, self.output)["added"], 0)
        self.assertEqual(self.output.read_bytes(), saved)
