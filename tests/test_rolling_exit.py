"""Chronology checks for the optional historical rolling exit comparison."""

import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from stock_pick_lab.hold_review import Pair
from stock_pick_lab.rolling_exit import Rolling

DAYS = tuple(date(2015, 1, 1) + timedelta(days=i * 2) for i in range(1500))
X = (D(1),) * 8
GOOD = [Pair(X, D(y), D(0)) for y in (-8, -5, 1)]
UNKNOWN = Pair(X, None, D(0))


def seeded(length=15):
    fit = Rolling(DAYS, length)
    fit.push(0, GOOD)
    for i in range(430, 900):
        fit.push(i, GOOD)
    return fit


class RollingTests(unittest.TestCase):
    def test_same_session_release_is_not_available_and_opening_signal_keeps_its_model(self):
        fit = seeded()
        now = fit.push(900, [Pair(X, D(9000), D(0))])
        self.assertTrue(now.approved)
        self.assertEqual(now.status, "approved")
        self.assertEqual(now.support["dates"], 252)
        self.assertEqual(now.support["observations"], 756)
        self.assertEqual(now.support["last_due"], str(DAYS[899]))
        self.assertEqual(now.support["first_due"], str(DAYS[648]))
        self.assertAlmostEqual(float(now.predict(X)), -4)
        today = fit.push(915, GOOD)
        self.assertAlmostEqual(float(today.predict(X)), -4)
        self.assertGreater(fit.push(916, GOOD).predict(X), 0)
        self.assertAlmostEqual(float(now.predict(X)), -4)
        with self.assertRaises(ValueError):
            fit.push(916, GOOD)

    def test_hold_period_and_empty_sessions_move_the_bounds_without_cherry_picking(self):
        fit = seeded(90)
        now = fit.push(900, GOOD)
        self.assertEqual(now.support["last_due"], str(DAYS[899]))
        self.assertTrue(now.ready)
        end = fit.push(1243, [])
        self.assertFalse(end.ready)
        self.assertEqual(end.support["dates"], 0)
        self.assertEqual(end.status, "no_fit")
        self.assertIsNone(end.predict(X))

    def test_fit_needs_three_years_overall_both_signs_and_recent_support(self):
        fit = Rolling(DAYS, 15)
        for i in range(400):
            self.assertFalse(fit.push(i, GOOD).ready)
        fit = Rolling(DAYS, 15)
        fit.push(0, GOOD)
        for i in range(500, 700):
            snap = fit.push(i, GOOD[:2])
        self.assertFalse(snap.ready)
        self.assertGreater(snap.support["observations"], 300)
        self.assertFalse(fit.push(1050, GOOD).ready)

    def test_unknown_requested_exit_blocks_both_halves_in_turn_and_then_expires(self):
        fit = seeded()
        self.assertTrue(fit.push(900, [UNKNOWN]).approved)
        self.assertTrue(fit.push(915, GOOD).approved)
        for i in range(916, 1169):
            snap = fit.push(i, GOOD)
            if i in (916, 1041, 1042, 1167):
                self.assertEqual(snap.status, "unknown_recent")
                self.assertEqual(snap.halves[int(i < 1042)]["unknown_requests"], 1)
                self.assertTrue(snap.ready)
        self.assertTrue(snap.approved)

    def test_review_uses_each_prior_decision_not_a_refit_on_the_same_labels(self):
        fit = seeded()
        with patch("stock_pick_lab.rolling_exit.Estimate.predict", return_value=D(1)):
            for i in range(900, 1031):
                fit.push(i, [*GOOD, UNKNOWN])
        result = fit.push(1042, GOOD)
        self.assertTrue(result.ready)
        self.assertLess(result.predict(X), 0)
        self.assertEqual(result.status, "nonpositive")
        self.assertFalse(result.approved)
        self.assertEqual(result.halves[1]["unknown_requests"], 0)
        self.assertEqual(result.halves[1]["gain_bps"], 0)

    def test_equal_date_weight_and_short_review_half(self):
        fit = Rolling(DAYS, 15)
        fit.push(0, GOOD)
        for i in range(600, 720):
            fit.push(i, GOOD if i % 2 else [Pair(X, D(4), D(0))] * 9)
        snap = fit.push(735, GOOD)
        self.assertTrue(snap.ready)
        self.assertEqual(snap.status, "short_history")
        self.assertEqual(snap.predict(X), 0)
        self.assertEqual(snap.halves[0]["gain_bps"], None)

    def test_balanced_prior_dates_cannot_pass_from_positive_roundoff(self):
        fit = seeded()
        for i in range(966, 1026):
            labels = (-1, -1, -1) if i % 4 == 2 else (1, 0, 0)
            fit.push(i, [Pair(X, D(v), D(0)) for v in labels])
        frozen = fit.push(1107, [])
        self.assertEqual(frozen.halves[1]["gain_bps"], 0)
        self.assertEqual(frozen.status, "nonpositive")
