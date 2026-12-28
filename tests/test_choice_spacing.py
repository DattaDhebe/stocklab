"""Issuer reservations and overlapping decision windows on synthetic sessions."""

import unittest
from itertools import combinations, combinations_with_replacement, pairwise

from stock_pick_lab.choice_spacing import DisjointWindows, Spacing


def orders(direction=(), profit=()):
    return {"direction_first": direction, "profit_first": profit}


def split(first=(), repeat=()):
    return {"first": first, "repeat": repeat}


class SpacingTests(unittest.TestCase):
    def test_inclusive_boundary_and_repeats_do_not_move_it(self):
        spacing = Spacing(3)
        names = orders(("OLD",))
        issuers = {"OLD": "company"}
        self.assertEqual(spacing.add(0, names, issuers), orders(split(("OLD",)), split()))
        self.assertEqual(spacing.add(1, names, issuers), orders(split(repeat=("OLD",)), split()))
        # Continue the same stream across changes of symbol and reporting period.
        names, issuers = orders(("NEW",)), {"NEW": "company"}
        self.assertEqual(spacing.add(3, names, issuers), orders(split(repeat=("NEW",)), split()))
        self.assertEqual(spacing.add(4, names, issuers), orders(split(("NEW",)), split()))
        self.assertEqual(spacing.add(7, names, issuers), orders(split(repeat=("NEW",)), split()))

    def test_independent_arms_preserve_rank_and_never_backfill(self):
        spacing = Spacing(4)
        issuers = {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta", "A2": "alpha"}
        self.assertEqual(spacing.add(10, orders(("A", "B"), ("C",)), issuers),
                         orders(split(("A", "B")), split(("C",))))
        self.assertEqual(spacing.add(11, orders(("B", "C", "A"), ("A2", "C", "B")), issuers),
                         orders(split(("C",), ("B", "A")), split(("A2", "B"), ("C",))))
        self.assertEqual(spacing.add(14, orders(), {}), orders(split(), split()))
        # First direction reservation expired, whereas profit started one session later.
        self.assertEqual(spacing.add(15, orders(("A2", "D"), ("A", "D")), issuers),
                         orders(split(("A2", "D")), split(("D",), ("A",))))
        self.assertEqual(spacing.add(40, orders(("D",), ("D",)), issuers),
                         orders(split(("D",)), split(("D",))))

    def test_reused_ticker_reserves_each_issuer_separately(self):
        spacing = Spacing(3)
        same = orders(("A",), ("A",))
        for i, issuer in enumerate(("old", "new")):
            self.assertEqual(spacing.add(i, same, {"A": issuer}), orders(split(("A",)), split(("A",))))
        self.assertEqual(spacing.add(2, orders(("B", "A")), {"A": "new", "B": "old"}),
                         orders(split(repeat=("B", "A")), split()))

    def test_strict_session_and_horizon_types(self):
        for length in (0, -1, True, 1.0, "1", None):
            with self.subTest(length=length), self.assertRaises(ValueError):
                Spacing(length)
        spacing = Spacing(1)
        for i in (-1, False, 0.0, "0", None):
            with self.subTest(i=i), self.assertRaises(ValueError):
                spacing.add(i, orders(), {})
        spacing.add(1, orders(), {})
        for i in (1, 0):
            with self.subTest(i=i), self.assertRaises(ValueError):
                spacing.add(i, orders(), {})
        self.assertEqual(spacing.add(2, orders(), {}), orders(split(), split()))

    def test_invalid_lists_and_issuer_maps_never_partially_reserve(self):
        issuers = {"A": "one", "B": "two", "C": "three", "D": "four", "A2": "one"}
        good = orders(("A",), ("B",))
        bad_rows = [(row, issuers) for row in (
            None, (), {}, {"direction_first": ()}, dict(good, extra=()),
            orders(("A",), ("B", "B")), orders(("A",), ("A", "A2")),
            orders(("A", "B", "C", "D")), orders("A"), orders(["A"]),
            orders(([],)), orders((None,)), orders((1,)), orders(("UNKNOWN",)),
        )]
        bad_rows.extend((good, mapping) for mapping in (
            [], None, {}, {"A": "one"}, {"A": 1, "B": "two"}, {"A": " ", "B": "two"},
            {"A": "one", "B": ""}, {"A": None, "B": "two"}, {1: "one", "B": "two"},
        ))
        for row, mapping in bad_rows:
            spacing = Spacing(2)
            with self.subTest(row=row, mapping=mapping), self.assertRaises(ValueError):
                spacing.add(1, row, mapping)
            self.assertEqual(spacing.add(1, good, issuers), orders(split(("A",)), split(("B",))))


class DisjointWindowTests(unittest.TestCase):
    def test_contact_overlaps_and_discarded_end_does_not_extend_a_window(self):
        windows = DisjointWindows()
        self.assertEqual(windows.count, 0)
        for start, end, expected in ((0, 2, 1), (2, 4, 1), (3, 4, 2), (4, 4, 2), (5, 5, 3), (10, 20, 4)):
            windows.add(start, end)
            self.assertEqual(windows.count, expected)

    def test_maximum_count_matches_exhaustive_interval_subsets(self):
        for ends in combinations_with_replacement(range(7), 5):
            if any(end < i for i, end in enumerate(ends)):
                continue
            windows = DisjointWindows()
            for i, end in enumerate(ends):
                windows.add(i, end)
            maximum = max(n for n in range(6) for subset in combinations(range(5), n)
                          if all(ends[a] < b for a, b in pairwise(subset)))
            self.assertEqual(windows.count, maximum, ends)

    def test_strict_monotonicity_also_applies_to_discarded_intervals(self):
        windows = DisjointWindows()
        for start, end in ((-1, 1), (False, 1), (0, True), (0, -1), (1, 0), (0.0, 2), (0, "2"), (None, 0)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                windows.add(start, end)
        windows.add(0, 5)
        windows.add(3, 9)
        for start, end in ((3, 10), (1, 10), (6, 8)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                windows.add(start, end)
        self.assertEqual(windows.count, 1)
        windows.add(6, 9)
        self.assertEqual(windows.count, 2)
