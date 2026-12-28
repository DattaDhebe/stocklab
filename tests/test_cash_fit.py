"""Known cash is released only when its own observation window has elapsed."""

import unittest
from datetime import date, timedelta
from decimal import Decimal

from stock_pick_lab.cash_fit import CashFit, Inputs, Ridge
from stock_pick_lab.economics import _terms
from tests.test_economics import Tape

D = Decimal
START = date(2019, 1, 1)


def features(sign=1):
    return Inputs((D(0),) * 6, (D(0),) * 6, D(1), D(sign))


class CashFitTests(unittest.TestCase):
    def test_intercept_is_free_and_each_date_has_weight_one(self):
        model = Ridge(1)
        model.add(START, [((D(-1),), D(0))] * 50)
        model.add(START + timedelta(days=1), [((D(1),), D(54))])
        self.assertEqual(model.solve(), (27, 2))
        self.assertEqual(model.mean, 27)
        with self.assertRaises(ValueError):
            model.add(START, [((D(1),), D(1))])

    def test_size_scales_only_the_price_slopes_and_participation(self):
        x = Inputs((D(1),) * 6, (D(2),) * 6, D(3), D("-0.5"))
        self.assertEqual(x.direct, (3,) * 7 + (2,) * 5)
        self.assertEqual(x.augmented, x.direct + (D("-1.5"),))
        with self.assertRaises(ValueError):
            Inputs(x.price, x.opening, D(0), D(0))

    def training(self, n=150, step=9, *, disputed=False, last=None):
        fit = CashFit()
        for i in range(n):
            day = START + timedelta(days=step*i)
            fit.begin(day)
            due = last if last and i == n-1 else day + timedelta(days=15)
            # Every known refusal has zero cash and no conditional return.
            fit.record(day + timedelta(days=1), due, [
                (features(), 1, D(12), D(".012")),
                (features(-1), 1, D(-4), D("-.004")),
                (features(), 0, D(0) if not disputed else None, None),
            ])
        return fit

    def test_freeze_does_not_learn_from_same_day_or_early_exits(self):
        yearly = date(2024, 1, 1)
        fit = self.training(last=yearly)
        fit.begin(yearly)
        self.assertEqual(fit.support()["cash"]["observations"], 149*3)
        self.assertEqual(fit.support()["opening"]["observations"], 150*3)
        fit.begin(date(2024, 12, 31))
        self.assertEqual(fit.support()["cash"]["observations"], 149*3)
        fit.begin(date(2025, 1, 1))
        self.assertEqual(fit.support()["cash"]["observations"], 150*3)

    def test_candidate_and_direct_share_controls_and_only_the_challenger_sees_breadth(self):
        fit = self.training()
        fit.begin(date(2024, 1, 2))
        terms = _terms(Tape(), None, 100000)
        positive, negative = [fit.predict(features(sign), D(100), 100, terms) for sign in (1, -1)]
        for field in ("zero", "mean", "direct", "conditional"):
            self.assertEqual(positive[field], negative[field])
        self.assertGreater(positive["participation"], 0)
        self.assertLess(negative["participation"], 0)
        self.assertAlmostEqual(float(positive["mean"]), 8/3)

    def test_no_forecast_on_thin_short_or_one_sided_evidence(self):
        for fit in (self.training(30), self.training(step=2), self.training(disputed=True)):
            fit.begin(date(2024, 1, 2))
            self.assertIsNone(fit.predict(features(), D(100), 100, _terms(Tape(), None, 100000)))
            self.assertFalse(fit.support()["ready"])

    def test_bad_chronology_and_damaged_labels_stop_the_comparison(self):
        for opening, end, labels in ((0, 15, []), (2, 1, []),
                                     (1, 15, [(features(), 0, D(23), None)]),
                                     (1, 15, [(features(), 1, D("NaN"), D(1))])):
            fit = CashFit()
            fit.begin(START)
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                fit.record(START + timedelta(days=opening), START + timedelta(days=end), labels)
