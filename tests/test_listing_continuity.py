"""Follow the dated selections even when their orders never settle."""

import unittest
from datetime import date, timedelta

from stock_pick_lab.listing_continuity import ListingContinuity


class ListingContinuityTests(unittest.TestCase):
    def setUp(self):
        self.history = ListingContinuity(("rank", "calls"))
        self.start = date(2025, 1, 7)

    def observe(self, offset, pairs, calls=()):
        day = self.start + timedelta(days=offset)
        if pairs is None:
            return self.history.add(day, None, [])
        rows = [{"ticker": "XLON:" + k, "issuer": v} for k, v in pairs]
        return self.history.add(day, {"rank": [r["ticker"] for r in rows],
                                      "calls": ["XLON:" + k for k in calls]}, rows)

    def test_first_date_shorter_lists_and_distinct_listing_count(self):
        first = [("ABC.L", "one"), ("00", "two"), ("C", "three")]
        self.assertIsNone(self.observe(0, first, ("00",)))
        change = self.observe(1, [("D", "four"), first[0]], ("D",))
        self.assertEqual(change["previous_signal_date"], "2025-01-07")
        rank = change["changes"]["rank"]
        self.assertEqual(rank["top_1"]["new_fraction"], 1)
        self.assertEqual(rank["top_3"], {"retained": 1, "added": 1, "departed": 2, "new_fraction": .5})
        self.observe(2, first)
        totals = self.history.report()["rank"]["top_3"]
        self.assertEqual((totals["selected_places"], totals["distinct_listings"]), (8, 4))
        self.assertEqual((totals["compared_places"], totals["added"], totals["retained"]), (5, 3, 2))
        self.assertEqual(totals["new_fraction"], 3 / 5)
        self.assertEqual(totals["departed"], 3)

    def test_reorder_changes_the_leader_but_keeps_the_same_set(self):
        rows = [("A", "west"), ("B", "east")]
        self.observe(0, rows)
        self.observe(2, rows[::-1])
        report = self.history.report()["rank"]
        self.assertEqual(report["top_1"]["changed_dates"], 1)
        self.assertEqual(report["top_3"]["changed_dates"], 0)
        self.assertEqual(report["top_3"]["new_fraction"], 0)

    def test_symbol_reuse_and_rename_are_distinct_from_issuer_concentration(self):
        for i, pair in enumerate([("01", "I"), ("02", "I"), ("02", "J")]):
            self.observe(i, [pair])
        result = self.history.report()["rank"]["top_1"]
        self.assertEqual(result["distinct_listings"], 3)
        self.assertEqual(result["distinct_issuers"], 2)
        self.assertEqual(result["retained"], 0)
        self.assertEqual(result["new_fraction"], 1)

    def test_missed_is_unknown_and_empty_is_an_observed_choice(self):
        self.assertIsNone(self.observe(0, None))
        self.assertIsNone(self.history.report())
        self.assertIsNone(self.observe(1, [("A", "I")]))
        self.assertIsNone(self.observe(2, None))
        same = self.observe(3, [("A", "I")])
        self.assertEqual((same["previous_signal_date"], same["missed_between"]), ("2025-01-08", 1))
        self.assertEqual(same["changes"]["rank"]["top_3"]["retained"], 1)
        empty = self.observe(4, [])["changes"]["rank"]["top_3"]
        self.assertEqual(empty["departed"], 1)
        self.assertIsNone(empty["new_fraction"])
        again = self.observe(5, [("A", "I")])
        self.assertEqual(again["changes"]["rank"]["top_1"]["added"], 1)
        result = self.history.report()
        self.assertEqual(result["rank"]["top_3"]["gap_comparisons"], 1)
        self.assertIsNone(result["calls"]["top_3"]["new_fraction"])

    def test_invalid_order_and_identity_fail_before_any_membership_changes(self):
        self.observe(0, [("A", "I")])
        for rows, calls in [([("A", "I"), ("B", "I")], ()), ([("A", "I")], ("B",)),
                            ([("A", "I"), ("A", "J")], ()), ([("A", "I")], ("A", "A")),
                            ([("A", "")], ()), ([(x, x) for x in "ABCD"], ())]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.observe(1, rows, calls)
        with self.assertRaises(ValueError):
            self.observe(0, [])
        self.assertEqual(self.observe(1, [("A", "I")])["changes"]["rank"]["top_3"]["retained"], 1)
