"""A new comparison must never inherit a review computed from an earlier book."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import portfolio_risk
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair


class RiskBookConsistencyTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "account.json"
        data = fixture(count=1)
        data["listings"].append({**data["listings"][0], **_OTHER})
        self.market = Evidence(_Manifest(data), SESSION, None).market()

    def replay(self, data, change=None, pin=None):
        self.path.write_text(json.dumps(data), encoding="utf8")
        review = portfolio_risk._review

        def after_review(*args):
            result = review(*args)
            if callable(change):
                change()
            elif change is not None:
                self.path.write_bytes(change)
            return result

        with patch.object(portfolio_risk, "_review", after_review):
            return portfolio_risk.review_risk(self.market, self.path, prior_risk_id=pin)

    def test_a_repriced_holding_cannot_reuse_the_earlier_loss_check(self):
        for original, replacement in (
            (account(snapshot(-60, 100)), account(snapshot(-60, 90))),
            (_book(_pair(-60)), _book(_pair(-60, held=90))),
        ):
            with self.subTest(version=original["format"]):
                saved = self.replay(original)
                self.assertEqual(saved["reviews"][0]["entry_check"], "within_limits")
                raw = json.dumps(replacement).encode()
                with self.assertRaisesRegex(ValueError, "changed during risk review"):
                    self.replay(original, raw, saved["risk_id"])
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertEqual(portfolio_risk.review_risk(self.market, self.path)["status"], "suspended")
                with self.assertRaisesRegex(ValueError, "prior risk ID"):
                    portfolio_risk.review_risk(self.market, self.path, prior_risk_id=saved["risk_id"])

    def test_same_price_with_a_new_trade_or_receipt_also_requires_a_fresh_review(self):
        for side in ("primary", "secondary"):
            for clock, seconds in (("event_at", -59), ("received_at", -58)):
                with self.subTest(side=side, clock=clock):
                    pair = _pair(-60)
                    pair[side]["quotes"][0][clock] = stamp(seconds)
                    with self.assertRaisesRegex(ValueError, "changed during risk review"):
                        self.replay(_book(_pair(-60)), json.dumps(_book(pair)).encode())

    def test_missing_unreadable_malformed_and_oversized_replacements_fail_closed(self):
        data = _book(_pair(-60))
        raw = json.dumps(data).encode()
        for bad in (b"{", b"\xff", b'{"format":2,' + raw[1:], raw + b" " * portfolio_risk._LIMIT):
            with self.subTest(size=len(bad)), self.assertRaisesRegex(ValueError, "changed during risk review"):
                self.replay(data, bad)
        with self.assertRaisesRegex(ValueError, "changed during risk review"):
            self.replay(data, self.path.unlink)

        def deny():
            self.enterContext(patch.object(Path, "open", side_effect=PermissionError("unreadable")))

        with self.assertRaisesRegex(ValueError, "changed during risk review"):
            self.replay(data, deny)

    def test_reformat_preserves_identity_but_a_type_change_or_new_decimal_does_not(self):
        data = _book(_pair(-60, held=100.125))
        saved = self.replay(data)
        formatted = json.dumps(data, indent=2, sort_keys=True).encode("utf-8-sig")
        again = self.replay(data, formatted, saved["risk_id"])
        self.assertEqual(again["risk_id"], saved["risk_id"])
        self.assertTrue(again["prior_verified"])
        for old, new in ((b"100.125", b"100.125000000000000001"), (b"100.125", b'{"decimal":"100.125"}'),
                         (b'"format": 2', b'"format": 2.0'), (b"true", b"1")):
            altered = formatted.replace(old, new, 1)
            self.assertNotEqual(altered, formatted)
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, "changed during risk review"):
                self.replay(data, altered)

    def test_append_requires_fresh_replay_and_accepts_the_original_prefix(self):
        original = _book(_pair(-60))
        pin = self.replay(original)["risk_id"]
        raw = json.dumps(_book(_pair(-60), _pair(-30))).encode()
        with self.assertRaisesRegex(ValueError, "changed during risk review"):
            self.replay(original, raw, pin)
        later = portfolio_risk.review_risk(self.market, self.path, prior_risk_id=pin)
        self.assertTrue(later["prior_verified"])
        self.assertEqual(later["reviews"][0]["risk_id"], pin)
        self.assertNotEqual(later["risk_id"], pin)
