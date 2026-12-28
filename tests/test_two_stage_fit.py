"""Independent cash and opening estimates on fictional dated orders."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.cash_fit import CashFit, Inputs
from stock_pick_lab.economics import _terms
from tests.test_cash_fit import START, features
from tests.test_economics import Tape

D = Decimal
COUNT = 120
FIRST = date(2024, 1, 1)


def rows():
    # The opening and final labels can differ following a correction.
    return [(features(2), 1, D(12), D(".012")),
            (features(-2), None, D(-3), D("-.003")),
            (features(3), 0, D(0), D(".001")),  # completed at break-even
            (features(-1), 0, D(0), None),       # refused
            (features(1), 1, None, None)]        # sale unresolved


def feed(fit, day, batch, *, due=None):
    fit.begin(day)
    fit.record(day + timedelta(days=1), due or day + timedelta(days=15), batch)


def train(fit, batch, n=COUNT, step=10):
    for i in range(n):
        feed(fit, START + timedelta(days=i * step), batch)
    fit.begin(FIRST)


def project(fit, x=None):
    x = x or features()
    return fit.project(x, D(100), int(x.size * 100), _terms(Tape(), None, 100000))


class TwoStageTests(unittest.TestCase):
    @research_arithmetic()
    def test_zero_sale_is_retained_and_original_controls_are_identical(self):
        original, alternative = CashFit(), CashFit(challenger="two_stage")
        for fit in (original, alternative):
            train(fit, rows())
        baseline, parts = project(original)
        self.assertIsNone(parts)
        scores, parts = project(alternative)
        self.assertEqual(set(scores), {"mean", "zero", "conditional", "direct", "two_stage"})
        for key in ("mean", "zero", "conditional", "direct"):
            self.assertEqual(scores[key], baseline[key])
        self.assertEqual(scores["mean"], D("2.25"))
        self.assertEqual(set(parts), {"net_if_purchased", "purchase_probability"})
        self.assertTrue(all(type(v) is D for v in parts.values()))
        self.assertEqual(parts["purchase_probability"], D(".5"))
        self.assertAlmostEqual(parts["net_if_purchased"], D(3))
        self.assertAlmostEqual(scores["two_stage"], D("1.5"))
        self.assertEqual(project(alternative, features(-4)), (scores, parts))
        self.assertEqual(alternative.predict(features(), D(100), 100, _terms(Tape(), None, 100000)), scores)
        support = alternative.support()
        self.assertEqual((support["purchases"], support["non_purchases"]), (240, 240))
        self.assertEqual((support["break_even_sales"], support["refusals"]), (120, 120))
        self.assertEqual(support["net_if_purchased"]["observations"], 360)
        self.assertEqual(support["net_if_purchased"], support["sales"])
        self.assertEqual(support["cash"]["observations"], 480)
        self.assertEqual(set(support) - original.support().keys(), {
            "annual_latest_release", "monthly_latest_release", "purchases", "non_purchases",
            "net_if_purchased", "break_even_sales"})
        json.dumps(support, allow_nan=False)

    @research_arithmetic()
    def test_independent_ridge_solution_on_all_dimensions_and_clipped_probability(self):
        fit = CashFit(challenger="two_stage")
        # Each date contains only one feature vector, alternating signs.
        # Unequal cross sections still have equal total weight. Centering the
        # 12 columns gives 12 copies of s and the centered cash target is 6s.
        for i in range(COUNT):
            s = D(1 if i % 2 else -1)
            x = Inputs((s / (3 + s),) * 6, (s,) * 6, 3 + s, -s)
            completed = (x, int(s > 0), 4 + 6 * s, D(".01"))
            batch = [completed] * (7 if s > 0 else 1) + [(x, None, D(0), None)]
            feed(fit, START + timedelta(days=i * 10), batch)
        fit.begin(FIRST)
        # Exact rank-one normal equations with free intercept and penalty 25.
        net_slope = Fraction(6 * COUNT, 25 + 12 * COUNT)
        opening_slope = Fraction(COUNT, 2 * (25 + 6 * COUNT))
        for value, size in ((-4, 1), (-1, 2), (0, 3), (1, 2), (4, 4)):
            opening = (D(value),) * 3 + (D(2),) + (D(value),) * 2
            x = Inputs((D(".5"),) * 6, opening, D(size), D(-3))
            scores, parts = project(fit, x)
            probability = min(1, max(0, Fraction(1, 2) + opening_slope * (5 * value + 2)))
            cash = 4 + net_slope * (size - 3 + 3 * size + 5 * value)
            with self.subTest(value=value, size=size):
                self.assertAlmostEqual(float(parts["purchase_probability"]), float(probability), places=14)
                self.assertAlmostEqual(float(parts["net_if_purchased"]), float(cash), places=14)
                self.assertAlmostEqual(float(scores["two_stage"]), float(cash * probability), places=14)
                self.assertEqual(scores["two_stage"], parts["purchase_probability"] * parts["net_if_purchased"])
        loss = Inputs((D(-1),) * 6, (D(0),) * 6, D(3), D(0))
        scores, parts = project(fit, loss)
        self.assertAlmostEqual(parts["purchase_probability"], D(".5"), places=70)
        self.assertAlmostEqual(float(scores["two_stage"]), float((4 - 18 * net_slope) / 2), places=14)
        self.assertLess(scores["two_stage"], 0)

    def test_each_release_is_strictly_earlier_than_its_own_freeze(self):
        fit = CashFit(challenger="two_stage")
        last_day = FIRST - timedelta(days=1)
        for i in range(COUNT):
            day = START + timedelta(days=i * 10)
            feed(fit, day, rows())
        feed(fit, last_day, [(features(), 1, D(9000), D(1))], due=date(2024, 2, 1))
        fit.begin(FIRST)
        initial = fit.support()
        self.assertEqual(initial["monthly_latest_release"], str(day + timedelta(days=1)))
        self.assertEqual(initial["annual_latest_release"], str(day + timedelta(days=15)))
        _, original = project(fit)
        fit.begin(date(2024, 2, 1))
        before = fit.support()
        self.assertEqual(before["monthly_latest_release"], "2024-01-01")
        self.assertEqual(before["annual_latest_release"], initial["annual_latest_release"])
        _, later = project(fit)
        self.assertGreater(later["purchase_probability"], original["purchase_probability"])
        self.assertEqual(later["net_if_purchased"], original["net_if_purchased"])
        feed(fit, date(2024, 12, 30), [(features(), 1, D(123), D(0))], due=date(2025, 1, 1))
        fit.begin(date(2025, 1, 1))
        self.assertEqual(fit.support()["annual_latest_release"], "2024-02-01")
        self.assertGreater(project(fit)[1]["net_if_purchased"], later["net_if_purchased"])
        self.assertEqual(fit.support()["net_if_purchased"]["observations"], 361)
        fit.begin(date(2026, 1, 1))
        self.assertEqual(fit.support()["annual_latest_release"], "2025-01-01")
        self.assertEqual(fit.support()["net_if_purchased"]["observations"], 362)

    def test_shared_opening_does_not_share_annual_cash_or_double_count_dates(self):
        owner = CashFit(challenger="two_stage")
        other = CashFit(challenger="two_stage", opening_from=owner)
        for i in range(COUNT):
            day = START + timedelta(days=i * 10)
            feed(owner, day, rows())
            revised = [(x, 0, n * 2 if n is not None else None, g) for x, _, n, g in rows()]
            feed(other, day, revised, due=day + timedelta(days=60))
        owner.begin(FIRST)
        other.begin(FIRST)
        for key in ("opening", "purchases", "non_purchases", "monthly_latest_release"):
            self.assertEqual(owner.support()[key], other.support()[key])
        self.assertEqual(owner.support()["opening"]["observations"], 480)
        self.assertNotEqual(owner.support()["annual_latest_release"], other.support()["annual_latest_release"])
        first, second = project(owner)[1], project(other)[1]
        self.assertEqual(first["purchase_probability"], second["purchase_probability"])
        self.assertAlmostEqual(second["net_if_purchased"], 2 * first["net_if_purchased"])
        owner.begin(FIRST + timedelta(days=1))
        with self.assertRaises(ValueError):
            project(other)

    def test_support_cannot_be_borrowed_from_refusals_or_one_sided_sales(self):
        batch = rows()
        for sample, n, step in ((batch, 119, 10), (batch, COUNT, 9),
                                (batch[:2] + batch[3:], COUNT, 10),
                                (batch[:3] + batch[4:], COUNT, 10),
                                (batch[:1] * 3 + batch[2:], COUNT, 10),
                                (batch[1:2] * 3 + batch[2:], COUNT, 10),
                                ([(x, 1, net, gross) for x, _, net, gross in batch], COUNT, 10)):
            fit = CashFit(challenger="two_stage")
            train(fit, sample, n, step)
            self.assertFalse(fit.support()["ready"])
            self.assertEqual(project(fit), (None, None))

    def test_exact_sale_minimum_and_empty_releases(self):
        batch = rows()
        for sales in (299, 300):
            fit = CashFit(challenger="two_stage")
            for i in range(COUNT):
                day = START + timedelta(days=i * 9 if i < COUNT - 1 else 1095)
                # Two known sales every date plus 59 or 60 break-even sales.
                extra = i < sales - 2 * COUNT
                feed(fit, day, batch[:2 + extra] + batch[3:])
            feed(fit, day + timedelta(days=30), [(features(), None, None, None)])
            fit.begin(FIRST)
            support = fit.support()
            self.assertEqual(support["net_if_purchased"], {
                "observations": sales, "dates": COUNT, "span_days": 1095, "sufficient": sales == 300})
            self.assertEqual(support["ready"], sales == 300)
            self.assertEqual(support["annual_latest_release"], str(day + timedelta(days=15)))
            self.assertEqual(support["monthly_latest_release"], str(day + timedelta(days=1)))

    def test_shared_model_must_be_same_mode_and_already_at_the_signal(self):
        for name in (True, None, "other"):
            with self.assertRaises(ValueError):
                CashFit(challenger=name)
        with self.assertRaises(ValueError):
            CashFit(challenger="two_stage", opening_from=CashFit())
        shared = CashFit(challenger="two_stage")
        other = CashFit(challenger="two_stage", opening_from=shared)
        with self.assertRaises(ValueError):
            other.begin(START)
        shared.begin(START)
        other.begin(START)
        support = other.support()
        self.assertIsNone(support["annual_latest_release"])
        self.assertIsNone(support["monthly_latest_release"])
        self.assertEqual((support["purchases"], support["non_purchases"]), (0, 0))
