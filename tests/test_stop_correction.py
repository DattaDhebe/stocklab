"""Frozen signal widths, matched training dates and unchanged prior portfolios."""

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.training_spacing import TrainingSpacing
from tests import test_gross_correction as prior
from tests.test_positive_feedback import LOSS, POSITIVE, REFUSAL, SALE, VIEW


def plan(width):
    stop = Fraction(100 - width)
    target = Fraction(100 + 2 * width)
    return {"close": 100., "stop": float(stop), "target": float(target)}, (stop, target)


class StopLearning(unittest.TestCase):
    def setUp(self):
        self.walk = WalkForward()
        self.study = TrainingSpacing(5, 2023, stop_correction=True)
        self.base = TrainingSpacing(5, 2023, gross_correction=True)
        self.start = date(2023, 10, 1)

    def batch(self, index, rows, direction=.5, forecast=POSITIVE):
        day = self.start + timedelta(index)
        end = day + timedelta(15)
        for obj in (self.walk, self.base, self.study):
            obj.begin(day)
        pending = []
        for rank, (width, sale, issuer) in enumerate(rows, 1):
            row, levels = plan(width)
            row.update(ticker=f"XNAS:S{index}-{rank}", issuer=issuer)
            refit = self.walk.project(direction, .5, forecast)
            self.base.project(rank, row, forecast, refit, end)
            self.study.project(rank, row, forecast, refit, end, levels=levels)
            pending.append((rank, refit, dict(VIEW, normal=sale, doubled=LOSS)))
        funded = self.study.funding(1)
        for rank, refit, outcomes in pending:
            self.walk.record(refit, end, outcomes)
            for obj in (self.base, self.study):
                obj.observe(rank, end, outcomes, False)
        return funded

    def test_a_single_signal_date_has_one_vote_and_outcomes_must_already_be_released(self):
        for i in range(100):
            self.batch(i, [(3, SALE, f"{i}-{j}") for j in range(3)])
        for i in range(100, 120):
            self.batch(i, [(6, LOSS, str(i))])
        early = self.batch(134, [(2, REFUSAL, "same"), (2, SALE, "same")])
        live = self.batch(135, [(6, LOSS, "same")])
        self.assertFalse(early["stop_estimate"].active)
        self.assertEqual(early["stop_estimate"].corrected, Decimal(".04"))
        self.assertEqual(live["gross_estimate"].corrected, Decimal(".0475"))
        # Normalized errors are +1 on 100 dates, -1 on 20. Add the penalty of 120 dates.
        self.assertEqual(live["stop_estimate"].corrected, Decimal(".06"))
        self.assertEqual(live["stop_fit"], live["spaced"])
        self.batch(151, [(12, REFUSAL, "last")])
        self.assertEqual(self.study.report(), self.base.report())
        self.assertEqual(self.study.gross.report(), self.base.gross.report())
        report = self.study.stop.report()
        last = report["details"][-1]
        self.assertEqual((last["training_sales"], last["training_dates"]), (320, 120))
        self.assertEqual((last["corrected"], last["percentage"], last["width"]), ("0.08", "0.0475", "0.12"))
        self.assertEqual(report["comparison"]["main"]["normal"]["active"]["completed"], 1)
        json.dumps(report, allow_nan=False)

    def test_weighted_regression_against_a_separate_two_parameter_solution(self):
        # Different offer counts and scaled residuals. No simulation outcomes enter the test forecast.
        a, b, c, u, v = 120, 0, 25, 0, 0
        for i in range(120):
            n = 2 if i % 2 else 3
            x = (-4, -1, 0, 2, 4)[i % 5]
            rows = [(3 + (j + i) % 9, SALE if (i + j) % 4 else LOSS, f"{i}-{j}") for j in range(n)]
            self.batch(i, rows, (x + 5) / 10)
            y = sum(Fraction(3 if sale is SALE else -6, width) for width, sale, _ in rows) / n
            a, b, c, u, v = a + 1, b + x, c + x*x, u + y, v + x*y
        estimate = self.batch(136, [(7, REFUSAL, "future")], 1.)["stop_estimate"]
        expected = ((c*u - b*v) + 4*(a*v - b*u)) / (a*c - b*b)
        self.assertTrue(estimate.active)
        self.assertLess(abs(Fraction(estimate.corrected) - (4 + 7*expected) / 100), Fraction(1, 10**70))

    def test_invalid_or_missing_protection_cannot_be_replaced_by_the_open_or_exit(self):
        from stock_pick_lab.gross_correction import StopPlan
        row, levels = plan(7)
        for bad in (None, (), (Fraction(0), Fraction(300)), (Fraction(100), Fraction(100)),
                    (levels[0], levels[1] + 1), (levels[0] + Fraction(1, 10**20), levels[1])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                StopPlan.from_offer(row, bad)
        for key, value in (("stop", 99), ("close", True), ("target", 111), ("close", float("inf"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                StopPlan.from_offer(dict(row, **{key: value}), levels)
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            record = self.batch(0, [(Fraction(1, 7), SALE, "test")], forecast={"judgment": "abstained"})
            self.assertIsNone(record["stop_estimate"].corrected)
        self.assertEqual(self.study.stop.report()["comparison"]["overall"]["normal"]["all"]["abstained"], 1)


class FundedStops(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prior.ReturnAccounts.setUpClass()
        cls.case = prior.ReturnAccounts()

    def offer(self, units):
        from stock_pick_lab.gross_correction import StopEstimate, StopPlan
        row = self.case.offer(".025")
        plan = StopPlan.from_offer(row, row["levels"])
        return dict(row, stop_fit="kept",
                    stop_estimate=StopEstimate.create(row["gross_estimate"], plan, Decimal(units)))

    def test_funded_changes_are_separate_from_both_controls(self):
        row = self.offer("-200")
        original = self.case.funded(row, gross_correction=True, order_review=True)
        reserve = Account.reserve

        def inspect(book, view, offers, *args):
            for item in offers:
                self.assertFalse({"stop_estimate", "gross_estimate", "isolated", "spacing_models"} & item.keys())
            return reserve(book, view, offers, *args)

        with patch.object(Account, "reserve", inspect):
            result = self.case.funded(row, stop_correction=True, order_review=True)
        for case, old in zip(result["scenarios"], original["scenarios"], strict=True):
            for account in ("original", "confirmed", "refit", "delayed", "spaced", "gross_fit"):
                self.assertEqual(case[account], old[account])
            self.assertEqual(case["stop_fit"]["reasons"], {"cost_hurdle": 1})
            self.assertEqual(case["stop_matches"]["stop_fit"]["all"]["completed"], 0)
            self.assertTrue(case["order_review"]["stop_fit"]["reconciled"])
            for key in ("spaced", "gross_fit"):
                self.assertEqual(case["stop_matches"][key]["all"]["completed"], 1)
                self.assertEqual(case["stop_fit_vs_" + key]["removed"]["completed"], 1)
                self.assertIs(case["stop_fit_vs_" + key]["checks"]["positive_net"], False)

    def test_funding_rechecks_plan_and_identity_before_veto(self):
        row = self.offer("1")
        estimate = row["stop_estimate"]
        for change in ({"stop_estimate": None}, {"stop_fit": "at_prior"},
                       {"stop_estimate": replace(estimate, issuer="stale")},
                       {"gross_estimate": replace(row["gross_estimate"], adjustment=Decimal(0))},
                       {"stop_estimate": self.offer("0")["stop_estimate"], "stop": row["stop"] * .9}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.case.funded(dict(row, **change), stop_correction=True)
        with self.assertRaisesRegex(ValueError, "stop"):
            self.case.funded(row, stop_correction=1)

    def test_cli_uses_all_three_baselines_and_keeps_insufficient_evidence(self):
        def cli(*args):
            return run(parser().parse_args(list(args)))

        with TemporaryDirectory() as tmp:
            demo = cli("demo", "--format", "horizon-replay", "--market", "us", "--compress",
                       "--output", str(Path(tmp) / "case"))
            args = ("--evidence", demo["evidence"], "--as-of", demo["as_of"], "--selector", "full",
                    "--book", demo["book"], "--study-id", demo["study_id"])
            old = cli("replay-horizons", *args, "--gross-correction")
            self.assertNotIn("stop_review", old)
            page = Path(tmp) / "stop.html"
            new = cli("replay-horizons", *args, "--stop-correction", "--funded-horizons",
                      "--order-dashboard", str(page))
            self.assertIn("Stop distance", page.read_text(encoding="utf-8"))
            self.assertEqual(new["stop_review"]["unknown"], 16)
            self.assertFalse(new["stop_review"]["automatic_promotion"])
            self.assertEqual(new["gross_review"]["unknown"], 10)
            self.assertNotEqual(new["evidence_id"], old["evidence_id"])
            for key in ("swing", "positional"):
                self.assertEqual(new[key]["gross_correction"], old[key]["gross_correction"])
                self.assertEqual(new[key]["training_spacing"], old[key]["training_spacing"])
                self.assertTrue(new[key]["stop_correction"]["details"])
            for case in new["funded"]["scenarios"]:
                self.assertEqual(case["stop_fit"]["sales"], case["spaced"]["sales"])
                self.assertEqual(case["stop_fit"]["sales"], case["gross_fit"]["sales"])
