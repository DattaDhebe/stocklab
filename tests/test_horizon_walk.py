"""Only original, released sales may influence a later research estimate."""

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_walk import WalkForward

FORECAST = {"profit_probability": .4, "profit_probability_exact": "0.4", "profit_prior": .45,
            "sale_rise_probability": .6, "sale_rise_probability_exact": "0.6", "sale_rise_prior": .5,
            "expected_gross": .04, "gross_prior": 0, "judgment": "below_prior"}
# The same compact label is reused across years. Only dated scenarios supply a session.
SALE = {"status": "completed", "reason": "time", "sale_rise": True, "win": True,
        "gross_return": .07, "net_return": .06, "net_pnl": 6.0}
VIEW = {"coverage": {"complete": True}, "normal": SALE, "doubled": SALE}


class HorizonWalkTests(unittest.TestCase):
    def test_compact_outcome_cannot_cross_the_window_if_signal_date_is_omitted(self):
        start = date(2022, 1, 1)
        end = start + timedelta(days=15)
        for cost in ("normal", "doubled"):
            for invalid in (start, end + timedelta(days=1)):
                with self.subTest(cost=cost, invalid=invalid):
                    walk = WalkForward()
                    walk.begin(start)
                    d = walk.project(.55, .55, FORECAST)
                    with self.assertRaises(ValueError):
                        walk.record(d, end, {**VIEW, cost: dict(SALE, day=str(invalid))})
                    self.assertFalse(walk.report()["mature_forecasts"])
                    walk.record(d, end, {**VIEW, cost: dict(SALE, day=str(end))})
                    walk.begin(end + timedelta(days=1))
                    self.assertEqual(walk.fit.sales, 1)

    def test_separate_early_sales_keep_the_full_release_clock_and_date_weight(self):
        expanded = WalkForward()
        day = date(2022, 1, 1)
        end = day + timedelta(days=15)
        expanded.begin(day)
        projection = expanded.project(.55, .55, FORECAST)
        omitted = dict(VIEW, coverage={"complete": False})
        early = dict(SALE, day="2022-01-02")
        prefix = {"first_gap": "2022-01-03", "normal": early, "doubled": {"status": "unresolved"}}
        for invalid in (dict(prefix, first_gap="2022-01-02"), dict(prefix, first_gap="2022-01-17")):
            with self.assertRaises(ValueError):
                expanded.record(projection, end, omitted, pre_gap=invalid)
        with self.assertRaises(ValueError):
            expanded.record(projection, end, VIEW, pre_gap=prefix)
        expanded.record(projection, end, VIEW)
        expanded.record(projection, end, omitted, pre_gap=prefix)
        expanded.record(projection, end, omitted, pre_gap=dict(prefix, normal={"status": "unresolved"}, doubled=early))
        expanded.begin(end)
        self.assertEqual(expanded.fit.sales, 0)
        expanded.begin(end + timedelta(days=1))
        self.assertEqual((expanded.fit.sales, expanded.fit.dates), (2, 1))

    def record(self, walk, day, results, days=15):
        walk.begin(day)
        estimates = [walk.project(.55, .55, FORECAST) for _ in results]
        for estimate, view in zip(estimates, results):
            walk.record(estimate, day + timedelta(days=days), view)
        return [estimate.report() for estimate in estimates]

    def test_strict_group_release_ignores_ineligible_or_revised_sales(self):
        walk = WalkForward()
        start = date(2022, 1, 1)
        for i, status in enumerate(("unfilled", "unresolved", "skipped")):
            self.record(walk, start + timedelta(days=i),
                        [VIEW, dict(VIEW, coverage={"complete": False}), dict(VIEW, normal={"status": status})])
        walk.begin(start + timedelta(days=15))
        self.assertEqual(walk.report()["released_sales"], 0)
        walk.begin(start + timedelta(days=16))
        self.assertEqual(walk.report()["released_sales"], 1)
        walk.begin(start + timedelta(days=18))
        self.assertEqual(walk.report()["released_sales"], 3)
        self.assertEqual(walk.report()["released_dates"], 3)
        with self.assertRaises(ValueError):
            walk.begin(start)

    def test_record_rejects_a_forged_release_or_support_before_counting_the_sale(self):
        start = date(2022, 1, 1)
        signal = date(2023, 1, 1)
        terminal = signal + timedelta(days=15)
        for changes in ({"through": None}, {"through": signal}, {"through": terminal}, {"through": start},
                        {"sales": 2}, {"dates": 2}, {"sales": True}, {"dates": 1.0},
                        {"status": "adjusted"}, {"status": "warmup_year"}, {"status": "abstained"}):
            with self.subTest(changes=changes):
                walk = WalkForward()
                self.record(walk, start, [VIEW])
                walk.begin(signal)
                decision = walk.project(.55, .55, FORECAST)
                self.assertEqual((decision.sales, decision.dates, decision.status), (1, 1, "insufficient_history"))
                before = walk.report()
                with self.assertRaises(ValueError):
                    walk.record(replace(decision, **changes), terminal, VIEW)
                self.assertEqual(walk.report(), before)
                # A rejected record cannot claim the signal's terminal date or
                # leave a sale in the future training queue.
                walk.record(decision, terminal + timedelta(days=1), VIEW)
                walk.begin(terminal + timedelta(days=2))
                self.assertEqual((walk.fit.sales, walk.fit.dates), (2, 2))

    def test_admission_requires_a_later_year_even_after_warmup_support_is_met(self):
        walk = WalkForward()
        for i in range(120):
            self.record(walk, date(2022, 1, 1) + timedelta(days=i), [VIEW] * 3)
        signal = date(2022, 12, 1)
        walk.begin(signal)
        warm = walk.project(.55, .55, FORECAST)
        self.assertEqual((warm.status, warm.sales, warm.dates), ("warmup_year", 360, 120))
        before = walk.report()
        with self.assertRaises(ValueError):
            walk.record(replace(warm, status="adjusted"), signal + timedelta(days=15), VIEW)
        self.assertEqual(walk.report(), before)
        walk.begin(date(2023, 1, 1))
        self.assertEqual(walk.fit.sales, 360)
        eligible = walk.project(.55, .55, FORECAST)
        self.assertEqual(eligible.status, "adjusted")
        before = walk.report()
        with self.assertRaises(ValueError):
            walk.record(replace(eligible, status="insufficient_history"), date(2023, 1, 16), VIEW)
        self.assertEqual(walk.report(), before)

    def test_changing_a_projection_before_scoring_does_not_rewrite_training_errors(self):
        walk = WalkForward()
        signal = date(2024, 9, 12)
        walk.begin(signal)
        projection = walk.project(.5, .55, FORECAST)
        baseline = walk.report()
        for actual in (replace(projection, models=None, status="abstained"),
                       replace(projection, feature=Decimal("1.25"))):
            with self.assertRaises(ValueError):
                walk.record(actual, signal + timedelta(days=15), VIEW)
        projection.models["original"]["profit"] = Decimal(".41")
        with self.assertRaises(ValueError):
            walk.record(projection, signal + timedelta(days=15), VIEW)
        self.assertEqual(walk.report(), baseline)

    def test_adjusted_denominators_include_unresolved_missing_and_refused_offers(self):
        walk = WalkForward()
        for i in range(120):
            self.record(walk, date(2021, 1, 1) + timedelta(days=i), [VIEW] * 3)
        self.record(walk, date(2022, 1, 1), [
            VIEW, dict(VIEW, normal={"status": "unresolved"}, doubled={"status": "unfilled"}),
            dict(VIEW, coverage={"complete": False})])
        self.record(walk, date(2022, 1, 2), [dict(VIEW, normal={"status": "skipped"},
                                                     doubled={"status": "unresolved"})])
        report = walk.report()
        normal = report["normal"]
        self.assertEqual(normal, report["by_signal_year"]["2022"]["normal"])
        self.assertEqual(normal["dispositions"], {"completed": 1, "unresolved": 1, "unfilled": 0,
                                                  "skipped": 1, "excluded": 1})
        self.assertEqual(normal["adjusted_offers"], 4)
        self.assertEqual(report["doubled"]["dispositions"]["unfilled"], 1)
        paired = normal["score_minus_original"]
        self.assertEqual(paired["paired"], 1)
        self.assertEqual(paired["profit_brier_bounds"], [-.27, .03])
        self.assertEqual(paired["sale_rise_brier_bounds"], [-.12, .08])
        self.assertEqual(report["released_sales"], 360)

    def test_one_vote_per_adjusted_signal_date_and_incomplete_winners_stay_separate(self):
        walk = WalkForward()
        for i in range(120):
            self.record(walk, date(2021, 1, 1) + timedelta(days=i), [VIEW] * 3)
        day = date(2022, 1, 1)
        flat = dict(SALE, win=False, net_pnl=0, net_return=0)
        self.record(walk, day, [VIEW, VIEW, VIEW])
        self.record(walk, day + timedelta(days=1), [dict(VIEW, normal=flat)])
        self.record(walk, day + timedelta(days=2), [VIEW, dict(VIEW, normal={"status": "unresolved"})])
        self.record(walk, day + timedelta(days=3), [dict(VIEW, normal={"status": "unfilled"})])
        self.record(walk, day + timedelta(days=4), [VIEW, dict(VIEW, coverage={"complete": False})])
        full = walk.report()["normal"]
        daily = full["by_date"]
        self.assertEqual(daily["dates"], 5)
        self.assertEqual(daily["incomplete"], 2)
        self.assertEqual((daily["no_sales"], daily["no_net_wins"], daily["with_net_win"]), (1, 1, 1))
        self.assertEqual(daily["score"]["selected_winner_dates"], 1)
        self.assertEqual(daily["original"]["missed_winner_dates"], 1)
        # Each of four dates with sales has one vote on error, even though
        # only one has all three outcomes. Unknown labels never enter the mean.
        self.assertEqual(daily["scored_dates"], 4)
        self.assertEqual(daily["original"]["profit_brier"], .31)
        self.assertEqual(daily["score"]["profit_brier"], .19)
        self.assertEqual(daily["score_minus_original"]["profit_brier_change"], -.12)
        self.assertEqual(full["score_minus_original"]["profit_brier_change"], -.17)
        doubled = walk.report()["doubled"]["by_date"]
        self.assertEqual((doubled["incomplete"], doubled["with_net_win"]), (1, 4))
        self.assertEqual(doubled, walk.report()["by_signal_year"]["2022"]["doubled"]["by_date"])

    def test_original_errors_not_corrected_errors_and_year_warmup(self):
        walk = WalkForward()
        start = date(2022, 1, 1)
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            for i in range(120):
                self.record(walk, start + timedelta(days=i), [VIEW] * (2 + i % 2))
            warm, = self.record(walk, date(2022, 12, 17), [VIEW])
            self.assertEqual(warm["status"], "warmup_year")
            self.assertEqual(warm["training_sales"], 300)
            self.assertEqual(warm["models"]["score"], warm["models"]["original"])
            # On Jan 1 the Dec 17 cohort is due and must still be withheld.
            first, second = self.record(walk, date(2023, 1, 1), [VIEW, VIEW])
            self.assertEqual(first, second)
            self.assertEqual(first["training_dates"], 120)
            self.assertEqual(first["training_sales"], 300)
            self.assertEqual(first["status"], "adjusted")
            self.assertEqual(first["models"]["score"]["judgment"], "kept")
            self.assertAlmostEqual(first["models"]["score"]["gross"], .055)
            self.assertEqual(first["models"]["score"]["profit"], .7)
            later, = self.record(walk, date(2023, 1, 17), [VIEW])
        self.assertAlmostEqual(later["models"]["score"]["profit"], .4 + .6 * 122 / 242)
        self.assertEqual(later["training_dates"], 122)
        self.assertEqual(later["training_sales"], 303)
        result = walk.report()
        self.assertFalse(result["automatic_promotion"])
        self.assertEqual(result["normal"]["completed"], 3)
        self.assertEqual(result["doubled"]["completed"], 3)
        self.assertEqual(result["by_signal_year"]["2023"]["normal"], result["normal"])
        self.assertLess(result["normal"]["score_minus_original"]["gross_mse_change_pp2"], 0)
        self.assertEqual(result["normal"]["score_minus_original"]["added"]["count"], 3)
        json.dumps(result, allow_nan=False)

    def test_evaluation_uses_each_cost_sample_but_training_uses_ordinary_sales(self):
        walk = WalkForward()
        for i in range(120):
            self.record(walk, date(2021, 1, 1) + timedelta(days=i), [VIEW] * 3)
        costly = dict(SALE, win=False, net_pnl=-1., net_return=-.01)
        self.record(walk, date(2022, 1, 1),
                    [dict(VIEW, normal={"status": "unresolved"}, doubled=costly),
                     dict(VIEW, doubled={"status": "unfilled"})])
        walk.begin(date(2022, 1, 17))
        self.assertEqual(walk.report()["released_sales"], 361)
        self.assertEqual(walk.report()["normal"]["completed"], 1)
        self.assertEqual(walk.report()["doubled"]["completed"], 1)
        report = walk.report()
        for cost, profit in (("normal", -.27), ("doubled", .33)):
            change = report[cost]["score_minus_original"]
            self.assertEqual(change, report["by_signal_year"]["2022"][cost]["score_minus_original"])
            self.assertEqual(change["paired"], 1)
            self.assertEqual(change["sale_rise_brier_change"], -.12)
            self.assertEqual(change["profit_brier_change"], profit)

    def test_abstentions_and_incomplete_paths_never_create_labels(self):
        walk = WalkForward()
        day = date(2022, 1, 1)
        walk.begin(day)
        abstention = walk.project(.6, .5, {"judgment": "abstained"})
        walk.record(abstention, day + timedelta(days=90), VIEW)
        self.assertIsNone(abstention.report()["models"])
        walk.begin(date(2023, 1, 1))
        self.assertEqual(walk.report()["released_dates"], 0)
        prediction = walk.project(.6, .5, FORECAST)
        self.assertEqual(prediction.report()["status"], "insufficient_history")
        with self.assertRaises(ValueError):
            walk.record(prediction, day, VIEW)
        self.assertEqual(walk.report()["released_sales"], 0)
        self.assertIsNone(walk.report()["normal"]["score_minus_original"]["gross_mse_change_pp2"])
        self.assertEqual(Decimal(str(prediction.report()["models"]["score"]["profit"])), Decimal("0.4"))
