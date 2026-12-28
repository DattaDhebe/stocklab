"""Reassess a frozen paper offer between two observations."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from tests import test_risk_entry_review as fixture
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _book, _pair


class WindowClockTests(unittest.TestCase):
    def setUp(self):
        case = self.case = fixture.RiskEntryReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.data = _book(_pair(-60))
        self.data["proposal"]["require_holding_reviews"] = True
        row = case.coverage(self.data)
        held = self.data["positions"][0]
        self.held = dict(row, ticker=held["ticker"], issuer=held["issuer"])
        case.source["entry_reviews"].append(self.held)

    def inspect(self, at, prior=None):
        path = self.case.path
        path.write_text(json.dumps(self.data), encoding="utf-8")
        market = Evidence(_Manifest(self.case.source), SESSION, None).market()
        return review_risk(market, path, risk_at=at, prior_risk_id=prior)["reviews"][-1]

    def test_age_boundary_preserves_the_original_decision(self):
        self.data["snapshots"][0]["secondary"]["quotes"][0]["event_at"] = stamp(-125)
        original = self.inspect(None)
        live = self.inspect(stamp(-35), original["risk_id"])
        stale = self.inspect(stamp(-35, 1), original["risk_id"])
        for row in (live, stale):
            self.assertEqual(row["risk_id"], original["risk_id"])
            self.assertEqual(row["joint_quantity"], 10)
            self.assertEqual(row["proposal_window"]["expires_at"], stamp(-35, 1))
            self.assertEqual(row["proposal_window"]["limits"], [
                {"ticker": self.held["ticker"], "source": "secondary", "reason": "event_age"}])
        self.assertEqual(live["proposal_window"]["quantity"], 10)
        self.assertEqual(live["proposal_window"]["status"], "available")
        self.assertEqual(stale["proposal_window"]["status"], "expired")
        self.assertIsNone(stale["proposal_window"]["quantity"])
        self.assertNotEqual(live["proposal_window"]["review_id"], stale["proposal_window"]["review_id"])

    def test_replacement_cannot_extend_a_saved_review(self):
        self.held["basis_expires_at"] = stamp(-10)
        original = self.inspect(stamp(-25))
        replacement = dict(self.held, received_at=stamp(-40), reviewed_at=stamp(-24),
                           basis_expires_at=stamp(90))
        self.case.source["entry_reviews"].append(replacement)
        self.assertEqual(self.inspect(stamp(-25)), original)
        changed = self.inspect(stamp(-24))
        self.assertEqual(changed["risk_id"], original["risk_id"])
        self.assertEqual(changed["proposal_window"]["changed"], [self.held["ticker"]])
        self.assertEqual(changed["proposal_window"]["status"], "review_changed")
        self.assertIsNone(changed["proposal_window"]["quantity"])
        self.assertEqual(self.inspect(stamp(-10))["proposal_window"]["status"], "expired")

    def test_later_review_and_unrelated_changes_are_separate(self):
        cutoff = stamp(-20)
        expected = self.inspect(cutoff)
        self.case.source["entry_reviews"].append(dict(self.held, ticker="XNAS:UNRELATED", reviewed_at=stamp(-40)))
        self.assertEqual(self.inspect(cutoff), expected)
        self.case.source["entry_reviews"].append(dict(self.held, reviewed_at=stamp(-15), complete=False))
        self.assertEqual(self.inspect(cutoff), expected)
        blocked = self.inspect(stamp(-14))["proposal_window"]
        self.assertEqual(blocked["status"], "review_changed")
        self.assertIsNone(blocked["quantity"])

    def test_rechecking_the_comparison_in_another_zone_is_idempotent(self):
        original = self.inspect(None)
        self.assertEqual(self.inspect("2025-01-05T22:29:05+05:30"), original)
        self.assertEqual(self.inspect(stamp(-55)), original)

    def test_unavailable_comparison_is_never_revived_by_later_coverage(self):
        self.held.update(received_at=stamp(-45), reviewed_at=stamp(-20))
        window = self.inspect(stamp(-10))["proposal_window"]
        self.assertEqual(window["status"], "withheld")
        self.assertIsNone(window["quantity"])
        self.assertIsNone(window["expires_at"])

    def test_review_expiry_excludes_the_exact_instant(self):
        self.held["source_expires_at"] = stamp(-10)
        live = self.inspect(stamp(-11, 999999))["proposal_window"]
        self.assertEqual(live["status"], "available")
        self.assertEqual(live["limits"], [
            {"ticker": self.held["ticker"], "source": None, "reason": "entry_review"}])
        self.assertEqual(self.inspect(stamp(-10))["proposal_window"]["status"], "expired")

    def test_bad_times_and_unguarded_rechecks_fail(self):
        for invalid in (stamp(-56), stamp(50000), "2025-01-05T17:00:00", stamp().replace("+00:00", "-00:00"),
                        stamp().replace("+00:00", ".0000001Z")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.inspect(invalid)
        del self.data["proposal"]["require_holding_reviews"]
        with self.assertRaisesRegex(ValueError, "require_holding_reviews"):
            self.inspect(stamp())

    def test_recheck_only_affects_last_snapshot_and_inputs_are_immutable(self):
        self.data["snapshots"].append(_pair(-30))
        original = deepcopy(self.data)
        base = self.case.review(self.data)
        path = self.case.path
        market = Evidence(_Manifest(self.case.source), SESSION, None).market()
        replay = review_risk(market, path, risk_at=stamp(61))
        self.assertEqual(base["reviews"][0], replay["reviews"][0])
        self.assertEqual(replay["reviews"][1]["proposal_window"]["status"], "expired")
        self.assertEqual(replay["risk_id"], base["risk_id"])
        self.assertEqual(json.loads(path.read_bytes()), original)


class ExampleTests(unittest.TestCase):
    def test_all_regions_expire_at_the_first_held_quote_without_repricing(self):
        cli = parser()
        for region in ("uk", "us", "japan", "india"):
            with self.subTest(region=region), TemporaryDirectory() as folder:
                panel, book = (str(Path(folder) / name) for name in ("prices.json", "account.json"))
                for kind, filename in (("entry-review", panel), ("risk-window", book)):
                    run(cli.parse_args(["demo", "--market", region, "--format", kind, "--output", filename]))
                args = ["review-risk", "--evidence", panel, "--risk-book", book, "--as-of", "2025-12-31"]
                current = run(cli.parse_args(args))
                row = current["reviews"][-1]
                end = (datetime.fromisoformat(row["compared_at"]) + timedelta(seconds=15, microseconds=1)).isoformat()
                self.assertEqual(row["proposal_window"]["expires_at"], end)
                self.assertEqual(row["proposal_window"]["quantity"], 100)
                expired = run(cli.parse_args([*args, "--risk-at", end]))
                self.assertEqual(expired["risk_id"], current["risk_id"])
                self.assertEqual(expired["reviews"][-1]["proposal_window"]["status"], "expired")
                self.assertIsNone(expired["reviews"][-1]["proposal_window"]["quantity"])
                self.assertFalse(expired["trading_authority"])
