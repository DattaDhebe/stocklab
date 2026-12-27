"""Keep the return regression and its later purchase decisions isolated from the picker."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.training_spacing import TrainingSpacing
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_positive_feedback import LOSS, POSITIVE, REFUSAL, SALE, VIEW


class ReturnLearning(unittest.TestCase):
    def setUp(self):
        self.walk = WalkForward()
        self.study = TrainingSpacing(4, 2023, gross_correction=True)
        self.default = TrainingSpacing(4, 2023)
        self.start = date(2023, 10, 1)

    def batch(self, i, rows, forecast=POSITIVE, direction=.5):
        day = self.start + timedelta(i)
        end = day + timedelta(15)
        for obj in (self.walk, self.default, self.study):
            obj.begin(day)
        pending = []
        for rank, (issuer, result) in enumerate(rows, 1):
            row = {"ticker": f"XNAS:S{i}-{rank}", "issuer": issuer}
            refit = self.walk.project(direction, .5, forecast)
            for obj in (self.default, self.study):
                obj.project(rank, row, forecast, refit, end)
            pending.append((rank, refit, dict(VIEW, normal=result, doubled=LOSS)))
        funded = self.study.funding(1)
        for rank, refit, outcomes in pending:
            self.walk.record(refit, end, outcomes)
            for obj in (self.default, self.study):
                obj.observe(rank, end, outcomes, False)
        return funded

    def test_equal_date_weights_full_release_and_identical_probability_outputs(self):
        for i in range(100):
            self.batch(i, [(str(i * 3 + j), SALE) for j in range(3)])
        for i in range(100, 120):
            self.batch(i, [(str(i * 3), LOSS)])
        early = self.batch(134, [("late", SALE)])
        live = self.batch(135, [("late", REFUSAL)])
        self.assertEqual(self.study.report(), self.default.report())
        self.assertEqual(early["gross_estimate"].corrected, Decimal(".04"))
        self.assertEqual(live["gross_estimate"].corrected, Decimal(".0475"))
        self.assertEqual(live["gross_fit"], live["spaced"])
        audit = self.study.gross.report()
        last = audit["details"][-1]
        self.assertFalse(last["training_reserved"])
        self.assertEqual(last["training_dates"], 120)
        self.assertEqual(last["training_sales"], 320)
        self.assertEqual(last["corrected"], "0.0475")
        main = audit["comparison"]["main"]
        self.assertEqual(main["normal"]["all"]["unfilled"], 1)
        self.assertEqual(main["doubled"]["all"]["adjusted"], 1)
        self.assertEqual(main["normal"]["all"]["adjusted"], 0)
        json.dumps(audit, allow_nan=False)

    def test_no_repeat_or_refusal_supplies_a_gross_label_and_no_clipping(self):
        high = dict(POSITIVE, expected_gross=4.)
        for i in range(160):
            self.batch(i, [(str(3 * i + j), LOSS) for j in range(3)], high)
        live = self.batch(180, [("Z", REFUSAL), ("Z", SALE)])
        self.assertLess(live["gross_estimate"].corrected, -1)
        self.batch(196, [("Z", LOSS)])
        self.assertEqual(self.study.gross.report()["details"][-1]["training_sales"], 480)
        self.assertEqual(self.study.report(), self.default.report())

    def test_abstention_keeps_the_offer_and_supplies_no_measurement(self):
        item = self.batch(0, [("X", SALE)], {"judgment": "abstained"})
        self.assertIsNone(item["gross_estimate"].corrected)
        sample = self.study.gross.report()["comparison"]["overall"]["normal"]["all"]
        self.assertEqual((sample["offers"], sample["abstained"], sample["completed"]), (1, 1, 0))
        self.assertIsNone(sample["corrected"]["mse"])


class ReturnAccounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = market(fixture(count=268))
        cls.terms = {k: _terms(cls.view, None, 100000, i) for i, k in enumerate(("normal", "doubled"), 1)}

    def offer(self, adjustment):
        from stock_pick_lab.gross_correction import GrossEstimate
        from tests.test_spacing_funding import vote
        v = self.view
        row = vote(v, 252, refit=True, spaced=True)
        forecast = GrossEstimate(v.sessions[252], row["ticker"], row["issuer"], 1,
                                 Decimal(".1"), Decimal(adjustment), True)
        return dict(row, gross_estimate=forecast, gross_fit="kept")

    def funded(self, row, **args):
        return compare_accounts(self.view, (252,), {"swing": {252: [row]}}, {"swing": 15},
                                self.terms, 100000, FundingOptions(), 1, set(), **args)

    def test_only_the_extra_account_receives_the_new_forecast(self):
        reserve = Account.reserve
        seen = []

        def inspect(account, view, offers, *args):
            self.assertNotIn("gross_estimate", offers[0])
            self.assertNotIn("spacing_models", offers[0])
            seen.append((account.confirmation, offers[0]["expected_gross"]))
            return reserve(account, view, offers, *args)

        for correction in ("-.1", "-2"):
            row = self.offer(correction)
            with patch.object(Account, "reserve", inspect):
                report = self.funded(row, gross_correction=True, order_review=True)
            self.assertEqual(sum(v != .1 for _, v in seen), 2)
            seen.clear()
            for case in report["scenarios"]:
                self.assertEqual(case["gross_fit"]["reasons"], {"cost_hurdle": 1})
                self.assertEqual(case["spaced"]["sales"]["completed"], 1)
                self.assertEqual(case["gross_fit_vs_spaced"]["removed"]["completed"], 1)
                self.assertEqual(case["gross_matches"]["spaced"]["all"]["completed"], 1)
                self.assertEqual(case["gross_matches"]["gross_fit"]["all"]["completed"], 0)
                self.assertTrue(case["order_review"]["gross_fit"]["reconciled"])

    def test_conflicting_vote_identity_and_unmatched_forecast_rejected(self):
        from dataclasses import replace
        row = self.offer(".05")
        forecast = row["gross_estimate"]
        for changed in ({"gross_fit": "at_prior"}, {"expected_gross": .2}, {"gross_estimate": None},
                        {"gross_estimate": replace(forecast, issuer="other")},
                        {"gross_estimate": replace(forecast, day=self.view.sessions[251])},
                        {"gross_estimate": replace(forecast, rank=2)}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.funded(dict(row, **changed), gross_correction=True)

    def test_cli_requires_a_funded_review_and_preserves_prior_accounts(self):
        def cli(*args):
            return run(parser().parse_args(list(args)))

        with TemporaryDirectory() as tmp:
            d = cli("demo", "--format", "horizon-replay", "--market", "us", "--compress",
                    "--output", str(Path(tmp) / "case"))
            inputs = ("--evidence", d["evidence"], "--as-of", d["as_of"], "--selector", "full",
                      "--book", d["book"], "--study-id", d["study_id"])
            with self.assertRaisesRegex(ValueError, "funded-horizons"):
                cli("replay-horizons", *inputs, "--order-review")
            dashboard = Path(tmp) / "orders.html"
            with self.assertRaisesRegex(ValueError, "funded-horizons"):
                cli("replay-horizons", *inputs, "--order-dashboard", str(dashboard))
            self.assertFalse(dashboard.exists())
            self.assertFalse(hasattr(parser().parse_args(["serve", *inputs]), "order_dashboard"))
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                cli("serve", *inputs, "--gross-correction")
            args = ("replay-horizons", *inputs, "--funded-horizons")
            control = cli(*args, "--training-spacing")
            review = cli(*args, "--gross-correction", "--order-dashboard", str(dashboard))
            before = dashboard.read_bytes()
            self.assertIn(b"<html", before.lower())
            compact = cli(*args, "--gross-correction", "--order-review", "--detail-limit", "0")
            self.assertEqual(before, dashboard.read_bytes())
            self.assertEqual(control["reservation_set_id"], review["reservation_set_id"])
            self.assertNotEqual(control["evidence_id"], review["evidence_id"])
            self.assertEqual(review["evidence_id"], compact["evidence_id"])
            self.assertEqual(review["funded"]["comparison_id"], compact["funded"]["comparison_id"])
            self.assertEqual(review["gross_review"]["unknown"], 10)
            for horizon in ("swing", "positional"):
                self.assertEqual(review[horizon]["training_spacing"], control[horizon]["training_spacing"])
                self.assertEqual(compact[horizon]["gross_correction"]["details"], [])
            for a, b in zip(control["funded"]["scenarios"], review["funded"]["scenarios"], strict=True):
                for key in a:
                    self.assertEqual(a[key], b[key])
                self.assertEqual(b["spaced"]["sales"], b["gross_fit"]["sales"])
                self.assertTrue(all(x["reconciled"] for x in b["order_review"].values()))
            json.dumps(review, allow_nan=False)
