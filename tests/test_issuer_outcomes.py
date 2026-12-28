"""Issuer concentration on a fixed set of historical or forward offers."""

import json
import unittest
from decimal import localcontext

from stock_pick_lab.issuer_outcomes import IssuerOutcomes


class IssuerOutcomesTests(unittest.TestCase):
    def test_empty_and_unanswered_offers_have_no_estimated_win_rate(self):
        sample = IssuerOutcomes()
        empty = {"offered": 0, "completed": 0, "wins": 0, "unresolved": 0, "unfilled": 0, "skipped": 0,
                 "offered_issuers": 0, "completed_issuers": 0, "largest_completed_count": 0,
                 "largest_completed_share_pct": None, "equal_issuer_win_rate_pct": None,
                 "omit_one_win_rate_range_pct": None, "omit_one_remaining_min": 0}
        self.assertEqual(sample.report(), empty)
        sample.add("ONE", "unresolved", None)
        sample.add("ONE", "unfilled", None)
        sample.add("TWO", "skipped", None)
        self.assertEqual(sample.report(), dict(empty, offered=3, offered_issuers=2,
                                               unresolved=1, unfilled=1, skipped=1))

    def test_repeated_offers_are_one_issuer_even_if_the_ticker_changes(self):
        sample = IssuerOutcomes()
        for won in (True, False, True, True):
            sample.add("OWNER", "completed", won)
        sample.add("ANOTHER", "unresolved", None)
        stats = sample.report()
        self.assertEqual((stats["offered_issuers"], stats["completed_issuers"]), (2, 1))
        self.assertEqual(stats["largest_completed_count"], 4)
        self.assertEqual(stats["largest_completed_share_pct"], 100)
        self.assertEqual(stats["equal_issuer_win_rate_pct"], 75)
        self.assertEqual(stats["omit_one_remaining_min"], 0)
        self.assertIsNone(stats["omit_one_win_rate_range_pct"])

    def test_unequal_support_weights_issuers_equally_but_keeps_actual_remaining_fills(self):
        rows = [("OWNER.A", "completed", won) for won in (True, True, False)]
        rows += [("OWNER.B", "completed", False)] * 4 + [("OWNER.C", "completed", True)] * 2
        rows += [("OWNER.C", "unresolved", None), ("OWNER.D", "unfilled", None), ("OWNER.D", "skipped", None)]
        # The mean of the three issuer rates is (2/3 + 0 + 1)/3.
        # Dropping A, B or C leaves 2/6, 4/5 or 2/7 of remaining sales profitable.
        expected = {"offered": 12, "completed": 9, "wins": 4, "unresolved": 1, "unfilled": 1, "skipped": 1,
                    "offered_issuers": 4, "completed_issuers": 3, "largest_completed_count": 4,
                    "largest_completed_share_pct": 400 / 9, "equal_issuer_win_rate_pct": 500 / 9,
                    "omit_one_win_rate_range_pct": [200 / 7, 80], "omit_one_remaining_min": 5}
        for order in (rows, reversed(rows)):
            sample = IssuerOutcomes()
            with localcontext(prec=2):
                for row in order:
                    sample.add(*row)
                stats = sample.report()
            self.assertEqual(stats, expected)
            self.assertNotIn("OWNER", json.dumps(stats, allow_nan=False))
            stats["omit_one_win_rate_range_pct"].clear()
            self.assertEqual(sample.report(), expected)

    def test_single_fill_per_issuer_and_ties(self):
        sample = IssuerOutcomes()
        sample.add("A", "completed", False)
        sample.add("B", "completed", True)
        self.assertEqual(sample.report()["omit_one_win_rate_range_pct"], [0, 100])
        sample.add("A", "completed", True)
        sample.add("B", "completed", False)
        stats = sample.report()
        self.assertEqual(stats["omit_one_win_rate_range_pct"], [50, 50])
        self.assertEqual(stats["largest_completed_share_pct"], 50)
        self.assertEqual(stats["omit_one_remaining_min"], 2)

    def test_invalid_offers_leave_the_report_unchanged(self):
        sample = IssuerOutcomes()
        sample.add("VALID", "completed", True)
        before = sample.report()
        invalid = [(value, "completed", True) for value in (None, 12, [], "", " ", "X ", "X" * 97)]
        invalid += [("X", value, None) for value in (None, [], "", "pending", "COMPLETED")]
        invalid += [("X", "completed", value) for value in (None, 1, 0, "false")]
        invalid += [("X", state, value) for state in ("unresolved", "unfilled", "skipped")
                    for value in (True, False, 0)]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ValueError):
                sample.add(*args)
        self.assertEqual(sample.report(), before)
