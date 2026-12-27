"""Incremental direction reports must equal batch calculations on fictional forecasts."""

import tracemalloc
import unittest
from collections import Counter
from math import nextafter
from random import Random
from statistics import fmean
from sys import getsizeof

from stock_pick_lab.shortlist import _Directions


def _batch(rows, prior):
    states = Counter(state for _, state in rows)
    known = [(p, int(s == "rise")) for p, s in rows if s in {"rise", "flat", "fall"}]
    n = len(known)
    attempts = n + states["unknown"]

    def grade(scores):
        correct = sum((p >= .5) == target for p, target in scores)
        cells = Counter((p >= .5, target) for p, target in scores)
        tp, tn = cells[True, 1], cells[False, 0]
        fp, fn = cells[True, 0], cells[False, 1]
        recall = tp / (tp + fn) if tp + fn else None
        specificity = tn / (tn + fp) if tn + fp else None
        return {
            "known": n, "correct": correct,
            "true_positive": tp, "false_positive": fp, "true_negative": tn, "false_negative": fn,
            "missed_rises": sum(p < .5 and target for p, target in scores),
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": recall, "specificity": specificity,
            "balanced_accuracy": fmean([recall, specificity]) if None not in (recall, specificity) else None,
            "accuracy": correct / n if n else None,
            "accuracy_bounds": ([correct / attempts, (correct + states["unknown"]) / attempts]
                                if attempts else None),
            "brier": fmean((p - target) ** 2 for p, target in scores) if n else None,
        }

    def reference(rate):
        return {"probability": rate, **grade([(rate, y) for _, y in known])}

    return {
        "scored": len(rows), "positive_predictions": sum(p >= .5 for p, _ in rows),
        "negative_predictions": sum(p < .5 for p, _ in rows),
        "unfilled": states["unfilled"], "unknown": states["unknown"],
        "coverage": n / attempts if attempts else None,
        "rises": states["rise"], "flat": states["flat"], "falls": states["fall"],
        **grade(known), "non_rise": reference(0),
        "prior": reference(prior) if prior is not None else None,
    }


class RunningMetricsTests(unittest.TestCase):
    def test_empty_unknown_unfilled_and_exact_half_boundary(self):
        tracker = _Directions()
        rows = []
        for pair in (None, (.8, "unfilled"), (.1, "unknown"), (.5, "rise"),
                     (nextafter(.5, 0), "flat"), (0, "rise"), (1, "fall"), (.75, "unknown")):
            if pair:
                tracker.add(*pair)
                rows.append(pair)
            for prior in (None, 0, .13, .5, 1):
                with self.subTest(count=len(rows), prior=prior):
                    self.assertEqual(tracker.report(prior), _batch(rows, prior))

    def test_repeated_and_distinct_probabilities_match_batch_for_both_call_classes(self):
        rng = Random(927)
        states = ("rise", "flat", "fall", "unknown", "unfilled")
        rows = [(rng.random(), rng.choice(states)) for _ in range(8191)]
        rows.extend([(.1, "rise"), (.85, "fall"), (.5, "flat"), (.25, "rise")] * 713)
        tracker = _Directions()
        for pair in rows:
            tracker.add(*pair)
        for prior in (None, .5, nextafter(.5, 0), .9101):
            self.assertEqual(tracker.report(prior), _batch(rows, prior))

    def test_small_errors_survive_large_terms_in_either_order(self):
        # Each small squared error is below one ulp of the leading term.
        rows = [(1, "fall"), (2.0 ** -537, "flat")] + [(2.0 ** -30, "fall")] * 8192
        for ordered in (rows, rows[::-1]):
            tracker = _Directions()
            for pair in ordered:
                tracker.add(*pair)
            self.assertEqual(tracker.report(.4), _batch(ordered, .4))

    def test_retained_memory_is_below_even_one_reference_per_known_row(self):
        count = 20_000
        reference_array = getsizeof([None] * count)
        for unique in (False, True):
            tracker = _Directions()
            tracing = tracemalloc.is_tracing()
            if not tracing:
                tracemalloc.start()
            try:
                start = tracemalloc.get_traced_memory()[0]
                for index in range(count):
                    tracker.add(index / count if unique else .65, "rise" if index % 2 else "flat")
                retained = tracemalloc.get_traced_memory()[0] - start
            finally:
                if not tracing:
                    tracemalloc.stop()
            with self.subTest(unique=unique):
                self.assertLess(retained, reference_array // 4)
                self.assertEqual(tracker.report(.33)["known"], count)
