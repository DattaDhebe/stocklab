"""Cross-cost comparisons on complete daily forecast pools."""

import itertools
import unittest
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.cash_ordering import CashOrdering, checked_ordering
from tests.test_cash_metrics import DAY, order


def pool(values):
    return [order(str(i), None, net or 0, direct, other, "unresolved" if net is None else "completed")
            for i, (net, direct, other) in enumerate(values)]


def evaluate(*days):
    book = CashOrdering("participation")
    for i, rows in enumerate(days):
        book.add(DAY + timedelta(days=i), rows, rows)
    return book.report()


def brute(*days):
    """Independently enumerate completions and compare every winner with every nonwinner."""
    possible = []
    for values in days:
        scores = []
        for bits in itertools.product([0, 1], repeat=sum(v[0] is None for v in values)):
            unknown = iter(bits)
            labels = [next(unknown) if row[0] is None else row[0] for row in values]
            pairs = [(a, b) for a, b in itertools.product(range(len(labels)), repeat=2)
                     if labels[a] and not labels[b]]
            if not pairs:
                scores.append(None)
                continue
            x, y = [sum(Fraction((values[a][j] > values[b][j]) + (values[a][j] >= values[b][j]), 2)
                        for a, b in pairs) / len(pairs) for j in (1, 2)]
            scores.append((x, y, y - x))
        possible.append(scores)
    means = []
    for case in itertools.product(*possible):
        mixed = [v for v in case if v is not None]
        if mixed:
            means.append([sum(column) / len(mixed) for column in zip(*mixed)])
    return [[float(min(column)), float(max(column))] for column in zip(*means)] if means else [None] * 3


class CashOrderingTests(unittest.TestCase):
    def test_both_forecasts_and_costs_matter_even_outside_the_original_three(self):
        a = pool([(2, 4, -1), (4, 5, 6), (-1, 3, 2), (8, 15, 9)])
        b = pool([(1, 4, 2), (0, 1, 3), (None, 3, 5), (0, 15, 9)])
        b[3].update(quantity=0, forecasts=None, status="unallocated", net=None)
        book = CashOrdering("participation")
        book.add(DAY, a, b[::-1])
        result = book.report()
        self.assertEqual([result[k] for k in ("orders", "winners", "nonwinners", "unknown")], [3, 1, 2, 0])
        self.assertEqual(result["direct"]["within_date_auc"], 1.)
        self.assertEqual(result["participation"]["within_date_auc"], 0.)
        self.assertEqual(result["difference"]["bounds"], [-1., -1.])
        self.assertEqual(result["participation"]["missed_winners"], 1)
        self.assertEqual(result["changed_leader_dates"], 1)
        self.assertEqual(result["direct"]["choice_dates"], 1)

    def test_known_refusals_can_disprove_a_win_but_cannot_supply_a_gain(self):
        a = pool([(None, 0, -1), (4, 1, 0), (None, 0, -1)])
        b = pool([(1, 9, -1), (2, 2, 2), (1, 1, 2)])
        b[0].update(status="unfilled", net=None)
        book = CashOrdering("participation")
        book.add(DAY, a, b)
        result = book.report()
        self.assertEqual([result[k] for k in ("winners", "nonwinners", "unknown")], [1, 1, 1])
        self.assertEqual(result["direct"]["single_dates"], 1)
        self.assertEqual(result["participation"]["idle_dates"], 1)
        self.assertEqual(result["changed_leader_dates"], 1)
        self.assertEqual(result["difference"]["within_date_auc"], 0.)

    def test_equal_dates_ties_exact_scores_and_no_trade_days(self):
        v = "1.000000000000000000000000000001"
        row = evaluate(pool([(1, v, 1), (0, 1, 1)]), pool([(1, -4, 0), (0, -3, -1), (0, -3, -1)]))
        self.assertEqual(row["direct"]["within_date_auc"], .5)
        self.assertEqual(row["participation"]["within_date_auc"], .75)
        self.assertEqual(row["difference"]["bounds"], [.25, .25])
        self.assertEqual(row["changed_leader_dates"], 0)
        self.assertEqual(row["direct"]["idle_dates"], 1)
        self.assertEqual(row["mixed_dates"], 2)

    def test_unknown_bounds_match_exhaustive_completions_including_optional_dates(self):
        days = ([(1, 1, 2), (0, 1, 5), (None, 4, 3), (None, 0, 4)],
                [(None, 1, 1), (None, 2, 0), (1, 3, 3)],
                [(0, 2, 1), (None, 2, 1)], [(None, 2, 1), (None, 1, 4)], [(None, 0, 1)])
        for n in range(len(days)):
            with self.subTest(start=n):
                row = evaluate(*map(pool, days[n:]))
                self.assertEqual([row[k]["bounds"] for k in ("direct", "participation", "difference")],
                                 brute(*days[n:]))
                self.assertEqual(row["mixed_dates"], int(n == 0))
                self.assertEqual(row["possible_mixed_dates"], max(0, 4 - n))
                if n:
                    self.assertIsNone(row["difference"]["within_date_auc"])

    def test_shared_labels_prevent_false_uncertainty_in_a_paired_difference(self):
        row = evaluate(pool([(1, 1, 1), (0, 2, 2), (None, 3, 3)]))
        self.assertNotEqual(*row["direct"]["bounds"])
        self.assertEqual(row["difference"]["bounds"], [0., 0.])

    def test_incomplete_forecast_withholds_entire_date_and_preserves_coverage(self):
        rows = pool([(1, 2, 3), (0, 1, 2)])
        rows[0]["forecasts"] = None
        result = evaluate([], rows, pool([(0, 0, 1)]))
        self.assertEqual([result[k] for k in ("empty_dates", "unscored_dates", "scored_dates")], [1, 1, 1])
        self.assertEqual(result["orders"], 1)
        self.assertIsNone(result["direct"]["bounds"])

    def test_validate_before_counting_and_reconcile_before_display(self):
        rows = pool([(1, 1, 1), (0, 2, 3)])
        book = CashOrdering("participation")
        for bad in (rows[:1], [rows[0], rows[0]], [dict(rows[0], rank=2), rows[1]],
                    [dict(rows[0], net=Decimal("NaN")), rows[1]]):
            with self.assertRaises(ValueError):
                book.add(DAY, rows, bad)
        book.add(DAY, rows, rows)
        with self.assertRaises(ValueError):
            book.add(DAY, rows, rows)
        metrics = CashMetrics()
        metrics.add(DAY, rows, None)
        window = {"normal": metrics.report(), "doubled": metrics.report(), "ordering": book.report(),
                  "states": {"mature": 1}, "scheduled_dates": 1}
        self.assertEqual(checked_ordering(window, "participation"), book.report())
        for key, value in (("mixed_dates", True), ("unknown", 1), ("orders", 1), ("empty_dates", 1),
                           ("difference", {"bounds": [-3, 1], "within_date_auc": .5})):
            bad = deepcopy(window)
            bad["ordering"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                checked_ordering(bad, "participation")
