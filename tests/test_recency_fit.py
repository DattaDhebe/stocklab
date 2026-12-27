"""Released binary outcomes on an irregular synthetic calendar."""

import unittest
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext

from stock_pick_lab.recency_fit import RecentSales

_ZERO = (Decimal(0),) * 3
_DAY = timedelta(days=1)


def _row(x, rise, profit):
    return Decimal(x), Decimal(rise), Decimal(profit)


def _batch_fit(records, day, feature):
    """Rebuild one held-out forecast from individual observations and their absolute ages."""
    with localcontext(prec=115):
        dates = [(rows, Decimal(2) ** (-Decimal((day - release).days) / 365))
                 for release, rows in records if rows and release < day]
        total = sum(weight for _, weight in dates)
        effective = total ** 2 / sum(weight ** 2 for _, weight in dates)
        points = [(x, rise, profit, mass * len(dates) / total / len(rows))
                  for rows, mass in dates for x, rise, profit in rows]
        a = 120 + sum(w for *_, w in points)
        b = sum(x * w for x, _, _, w in points)
        c = 25 + sum(x * x * w for x, _, _, w in points)
        score = [Decimal(0)]
        for col in (1, 2):
            y = sum(row[col] * row[-1] for row in points)
            xy = sum(row[0] * row[col] * row[-1] for row in points)
            slope = (xy - y * b / a) / (c - b * b / a)
            intercept = (y - slope * b) / a
            score.append(intercept + slope * feature)
        return tuple(score), float(effective)


class RecentSalesTests(unittest.TestCase):
    def test_empty_batches_and_leap_day_half_life(self):
        first = date(2020, 2, 29)
        model = RecentSales()
        self.assertEqual(model.predict(first, Decimal(0)), {
            "sales": 0, "dates": 0, "effective_dates": None, "eligible": False, "score": _ZERO})
        model.add_batch(first, [_row(-4, 1, 0)] * 3)
        model.add_batch(first + 120 * _DAY, [])
        model.add_batch(date(2021, 2, 28), [_row(4, -1, 0)])
        # Weights one half and one, regardless of unequal numbers of retained sales.
        result = model.predict(date(2021, 3, 1), Decimal(".1"))
        self.assertEqual(result, {"sales": 4, "dates": 2, "effective_dates": 1.8,
                                  "eligible": False, "score": _ZERO})
        self.assertEqual(model.predict(date.max, Decimal(".1")), result)

    def test_support_counts_before_decay_and_normalization(self):
        start = date(2000, 1, 1)
        for n, sales in ((119, 300), (120, 299), (120, 300)):
            book = RecentSales()
            for i in range(n):
                count = 2 + int(i < sales - 2 * n)
                book.add_batch(start + 365 * i * _DAY, [_row(0, ".5", "-.75")] * count)
            with self.subTest(sales=sales, dates=n):
                estimate = book.predict(date.max, Decimal(4))
                self.assertEqual((book.sales, book.dates), (sales, n))
                self.assertEqual(estimate["effective_dates"], 3.)
                self.assertEqual(estimate["eligible"], (n, sales) == (120, 300))
                self.assertEqual(estimate["score"], _row(0, ".25", "-.375") if estimate["eligible"] else _ZERO)

    def test_incremental_fit_matches_absolute_age_recomputation_on_later_signals(self):
        start = date(2018, 11, 15)
        records = []
        for i in range(135):
            release = start + (i * 7 + i % 4 + 422 * (i >= 121)) * _DAY
            count = 0 if i in (122, 124) else 2 + i % 2
            rows = [_row((i + j) % 9 - 4, (".17", "-.64", ".19")[(i + j) % 3],
                         (".05", ".36", "-.81")[(i * 5 + j) % 3]) for j in range(count)]
            records.append((release, rows))
        book = RecentSales()
        for i, (release, rows) in enumerate(records):
            book.add_batch(release, reversed(rows))
            if i not in (119, 120, 121, 122, 127, 134):
                continue
            for x in (Decimal("-3.245"), Decimal("2.3")):
                signal = release + _DAY
                expected, effective = _batch_fit(records, signal, x)
                observed = book.predict(signal, x)
                self.assertTrue(observed["eligible"])
                self.assertEqual(observed["effective_dates"], effective)
                self.assertEqual(observed["score"][0], Decimal(0))
                for v, ref in zip(observed["score"], expected, strict=True):
                    self.assertIs(type(v), Decimal)
                    self.assertLess(abs(v - ref), Decimal("1e-78"))

    def test_one_date_has_one_vote_and_host_precision_cannot_move_it(self):
        start = date(2020, 1, 1)
        books = RecentSales(), RecentSales()
        rows = [_row(-1, ".2", ".25"), _row(2, "-.7", ".75"), _row(1, ".1", "-.41")]
        with localcontext(prec=3, rounding=ROUND_DOWN) as ctx:
            ctx.clear_flags()
            ctx.traps[Inexact] = True
            for i in range(123):
                release = start + i * _DAY
                books[0].add_batch(release, iter(rows))
                books[1].add_batch(release, reversed(rows * (1 + i % 3)))
            a, b = (m.predict(date.max, Decimal(".91")) for m in books)
            self.assertNotEqual(a["sales"], b["sales"])
            self.assertEqual(a["score"], b["score"])
            self.assertEqual(a["effective_dates"], b["effective_dates"])
            self.assertFalse(any(ctx.flags.values()))

    def test_guard_every_release_including_empty_and_reject_invalid_rows_atomically(self):
        book = RecentSales()
        day = date(2024, 4, 3)
        good = _row(1, -.5, 0)
        book.add_batch(day, [good])
        before = book.predict(day + _DAY, Decimal(0))
        for bad in (None, [good, None], [good, (0, *good[1:])], [good, good[:2]],
                    [good, _row(1, "Infinity", 0)], [good, _row(1, 0, "NaN")]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                book.add_batch(day + _DAY, bad)
            self.assertEqual(before, book.predict(day + _DAY, Decimal(0)))
        book.add_batch(day + _DAY, [])
        for bad in (day - _DAY, day, day + _DAY, "2024-04-06", datetime(2025, 1, 1), None):
            with self.assertRaises(ValueError):
                book.add_batch(bad, [good])
            with self.assertRaises(ValueError):
                book.predict(bad, Decimal(0))
        for x in (1, None, Decimal("sNaN"), Decimal("Infinity")):
            with self.assertRaises(ValueError):
                book.predict(date.max, x)
        self.assertEqual(before, book.predict(date.max, Decimal(0)))
