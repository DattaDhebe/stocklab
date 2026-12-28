"""Compare probability bounds with every possible settlement and every draw."""

import unittest
from fractions import Fraction
from itertools import combinations, product
from math import comb

from stock_pick_lab.choice_bounds import winner_bounds


def brute_force(pool, chosen, reference):
    unresolved = [ticker for ticker, outcome in pool.items() if outcome is None]
    draws = list(combinations(pool, len(chosen)))
    cases = []
    for values in product((False, True), repeat=len(unresolved)):
        settled = {**pool, **dict(zip(unresolved, values, strict=True))}
        successes = {draw: int(any(settled[ticker] for ticker in draw)) for draw in draws}
        left, right = successes[chosen], successes[reference]
        chance = Fraction(sum(successes.values()), len(draws))
        cases.append({"chosen": left, "reference": right, "uniform": chance,
                      "chosen_minus_reference": left - right, "chosen_minus_uniform": left - chance,
                      "reference_minus_uniform": right - chance})
    return {key: [float(f(case[key] for case in cases)) for f in (min, max)] for key in cases[0]}


class ChoiceBoundsTests(unittest.TestCase):
    def test_every_shared_outcome_and_pair_of_small_shortlists(self):
        for count in range(1, 5):
            names = "ABCD"[:count]
            for outcomes in product((False, True, None), repeat=count):
                pool = dict(zip(names, outcomes, strict=True))
                for size in range(1, min(count, 3) + 1):
                    for chosen, reference in product(combinations(names, size), repeat=2):
                        self.assertEqual(winner_bounds(pool, chosen, reference),
                                         brute_force(pool, chosen, reference), (pool, chosen, reference))

    def test_known_winner_in_one_of_four_names_draw_two_without_replacement(self):
        pool = {"A": True, "B": False, "C": False, "D": False}
        result = winner_bounds(pool, ("B", "A"), ("C", "D"))
        self.assertEqual(result, {
            "chosen": [1.0, 1.0], "reference": [0.0, 0.0], "uniform": [0.5, 0.5],
            "chosen_minus_reference": [1.0, 1.0], "chosen_minus_uniform": [0.5, 0.5],
            "reference_minus_uniform": [-0.5, -0.5],
        })
        self.assertTrue(all(type(value) is float for interval in result.values() for value in interval))

    def test_only_possible_winner_is_shared_by_both_shortlists(self):
        pool = {"A": None, "B": False, "C": False}
        result = winner_bounds(pool, ("A", "B"), ("C", "A"))
        self.assertEqual(result["chosen_minus_reference"], [0.0, 0.0])
        self.assertEqual(result["uniform"], [0.0, 2 / 3])
        self.assertEqual(result["chosen_minus_uniform"], [0.0, 1 / 3])
        self.assertEqual(result["reference_minus_uniform"], [0.0, 1 / 3])
        self.assertEqual(pool, {"A": None, "B": False, "C": False})

    def test_six_distinct_unsettled_picks_and_a_seventh_outside_both_lists(self):
        pool = dict.fromkeys("ABCDEFG")
        left, right = ("A", "B", "C"), ("D", "E", "F")
        self.assertEqual(winner_bounds(pool, left, right), brute_force(pool, left, right))

    def test_large_pool_counts_unsettled_names_and_preserves_small_differences(self):
        pool = {str(i): True if i < 50000 else None for i in range(100000)}
        pool.update(A=False, B=False, C=False)
        result = winner_bounds(pool, ("1", "2", "3"), ("A", "B", "C"))
        draws = comb(len(pool), 3)
        self.assertEqual(result["chosen_minus_uniform"], [1 / draws, comb(50003, 3) / draws])
        self.assertEqual(result["reference_minus_uniform"],
                         [(1 - draws) / draws, (comb(50003, 3) - draws) / draws])

    def test_rejects_malformed_pool_and_non_boolean_outcomes_even_outside_shortlists(self):
        for bad in (None, [], {}, {"A": True, "": False}, {"A": True, " ": None}, {"A": False, 1: True},
                    *({"A": True, "B": value} for value in (0, 1, 0.0, 1.0, "False", [], {}))):
            with self.subTest(pool=bad), self.assertRaises(ValueError):
                winner_bounds(bad, ("A",), ("A",))

    def test_rejects_empty_unequal_repeated_missing_and_malformed_choices(self):
        pool = dict.fromkeys("ABCD")
        for left, right in (((), ()), (("A",), ("B", "C")), (("A", "A"), ("A", "B")),
                            (tuple(pool), tuple(pool)), (("E",), ("A",)), (([],), ("A",)),
                            (None, ("A",)), ("A", ("A",)), (["A"], ("A",))):
            for chosen, reference in ((left, right), (right, left)):
                with self.subTest(chosen=chosen, reference=reference), self.assertRaises(ValueError):
                    winner_bounds(pool, chosen, reference)
