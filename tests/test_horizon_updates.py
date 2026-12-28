"""Hold the fitted correction fixed before January without discarding proposed trades."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_walk import WalkForward
from tests.test_horizon_walk import FORECAST, SALE, VIEW

TIED = dict(FORECAST, profit_probability=.45, profit_probability_exact="0.45", judgment="at_prior")
HALF = dict(FORECAST, profit_probability=.5, profit_probability_exact="0.5",
            sale_rise_probability=.5, sale_rise_probability_exact="0.5", judgment="kept")
LOSS = dict(SALE, sale_rise=False, win=False, gross_return=-.01, net_return=-.02, net_pnl=-2.)
LOST = dict(VIEW, normal=LOSS, doubled=LOSS)


def batch(walk, signal, views):
    walk.begin(signal)
    for view in views:
        issued = walk.project(.5, .5, HALF)
        walk.record(issued, signal + timedelta(days=15), view)


def trained(n=120):
    walk = WalkForward(compare_updates=True)
    start = date(2022, 1, 1)
    for i in range(n):
        batch(walk, start + timedelta(days=i), [VIEW, LOST, VIEW, LOST])
    return walk


class UpdateTests(unittest.TestCase):
    def test_january_cutoff_precedes_the_first_signal_and_survives_later_releases(self):
        walk = trained()
        for i in range(3):
            batch(walk, date(2022, 12, 17 + i), [VIEW])
        walk.begin(date(2023, 1, 3))
        one = walk.project(.5, .5, TIED, first_offer=True)
        self.assertEqual(one.sales, 482)
        self.assertEqual(one.report()["year_start"]["judgment"], "at_prior")
        self.assertEqual(one.report()["models"]["score"]["judgment"], "kept")
        walk.begin(date(2023, 1, 4))
        two = walk.project(.5, .5, TIED)
        self.assertEqual(two.sales, 483)
        self.assertEqual(two.report()["year_start"], one.report()["year_start"])
        self.assertGreater(two.models["score"]["profit"], one.models["score"]["profit"])
        current = walk.report()["annual_updates"]["2023"]
        self.assertEqual(current["cutoff"], "2023-01-01")
        self.assertEqual(current["training_through"], "2022-05-15")
        self.assertEqual((current["training_sales"], current["training_dates"]), (480, 120))
        self.assertEqual(current["all"]["later"]["added"], 1)
        self.assertEqual(current["first_per_issuer"]["offers"], 1)
        self.assertEqual(current["first_per_issuer"]["later"]["offers"], 0)
        self.assertIsNone(current["first_per_issuer"]["rolling_rate_change_pp"])
        walk.begin(date(2024, 1, 4))
        three = walk.project(.5, .5, TIED)
        self.assertEqual(three.report()["year_start"]["judgment"], "kept")
        self.assertEqual(walk.report()["annual_updates"]["2023"], current)

    def test_no_midyear_backfill_or_replacement_for_an_unavailable_anchor(self):
        walk = trained(119)
        batch(walk, date(2022, 12, 17), [VIEW])
        walk.begin(date(2023, 1, 5))  # No forecasts on the first planned date.
        walk.begin(date(2023, 4, 3))
        issued = walk.project(.5, .5, TIED)
        self.assertEqual(issued.status, "adjusted")
        self.assertNotIn("year_start", issued.report())
        out = walk.report()["annual_updates"]
        self.assertEqual(out["2022"]["status"], "warmup_year")
        self.assertEqual(out["2023"]["status"], "insufficient_history")
        self.assertEqual(out["2023"]["training_dates"], 119)
        self.assertEqual(out["2023"]["all"]["offers"], 1)
        self.assertEqual(out["2023"]["all"]["uncompared"], 1)
        self.assertIsNone(out["2023"]["all"]["first_scored_date"])

    def test_input_and_fit_changes_reconcile_on_projected_offers_before_any_sale(self):
        walk = trained()
        walk.begin(date(2023, 1, 1))
        walk.project(.5, .5, {"judgment": "abstained"}, first_offer=True)
        batch(walk, date(2023, 1, 2), [VIEW])
        walk.begin(date(2023, 1, 18))
        walk.project(.5, .5, HALF, first_offer=True)
        walk.project(.5, .5, TIED)
        walk.project(.5, .5, FORECAST)
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            result = walk.report()
        sample = result["annual_updates"]["2023"]["all"]
        self.assertEqual(sample["first_scored_date"], "2023-01-02")
        self.assertEqual((sample["offers"], sample["abstained"], sample["uncompared"]), (5, 1, 0))
        self.assertEqual(sample["first_date"]["offers"], 1)
        self.assertEqual(sample["later"]["offers"], 3)
        self.assertEqual(sample["later"]["added"], 1)
        self.assertEqual(sample["later"]["removed"], 0)
        self.assertAlmostEqual(sample["frozen_rate_change_pp"], -200 / 3)
        self.assertAlmostEqual(sample["update_gap_change_pp"], 100 / 3)
        self.assertAlmostEqual(sample["rolling_rate_change_pp"], -100 / 3)
        self.assertEqual(result["normal"]["completed"], 1)
        self.assertFalse(result["automatic_promotion"])
        json.dumps(result, allow_nan=False)

    def test_new_projection_cannot_change_the_recorded_decision(self):
        walk = trained()
        walk.begin(date(2023, 2, 3))
        offer = walk.project(.5, .5, TIED)
        offer.year_start["profit"] = Decimal(".999")
        before = walk.report()
        with self.assertRaisesRegex(ValueError, "Changed projection"):
            walk.record(offer, date(2023, 2, 18), VIEW)
        self.assertEqual(walk.report(), before)

    def test_equal_selection_counts_preserve_opposite_changes_and_exact_ties(self):
        walk = trained()
        walk.begin(date(2023, 1, 2))
        source = walk.project(.9, .5, HALF)
        walk.record(source, date(2023, 1, 17), VIEW)
        walk.begin(date(2023, 1, 18))
        added = walk.project(.9, .5, TIED, first_offer=True)
        removed = walk.project(.1, .5, HALF, first_offer=True)
        self.assertEqual(added.year_start["judgment"], "at_prior")
        self.assertEqual(removed.year_start["judgment"], "kept")
        self.assertEqual(added.models["score"]["judgment"], "kept")
        self.assertNotEqual(removed.models["score"]["judgment"], "kept")
        years = walk.report()["annual_updates"]
        changed = years["2023"]["all"]["later"]
        self.assertEqual((changed["added"], changed["removed"]), (1, 1))
        self.assertEqual((changed["frozen_kept"], changed["rolling_kept"]), (1, 1))
        self.assertEqual(changed["update_gap_pp"], 0)
        self.assertEqual(years["2023"]["first_per_issuer"]["first_date"], changed)
        changed["added"] = 0
        self.assertEqual(walk.report()["annual_updates"]["2023"]["all"]["later"]["added"], 1)
