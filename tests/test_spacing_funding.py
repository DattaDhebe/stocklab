"""Isolate delayed model availability from the change to training observations."""

import json
import unittest
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def vote(view, index, *, refit, spaced=None, original=True):
    def model(keep):
        return {"gross": Decimal(".1"), "sale_rise": Decimal(".8"),
                "profit": Decimal(".65" if keep else ".3"), "judgment": "kept" if keep else "below_prior"}

    active = spaced is not None
    models = {
        "prior": dict(model(False), profit=Decimal(".4"), judgment="at_prior"),
        "original": model(original), "refit": model(refit),
        "delayed": model(refit if active else original),
        "spaced": model(spaced if active else original),
    }
    judgments = {name: models[name]["judgment"] for name in ("original", "refit", "delayed", "spaced")}
    return dict(offer(view, index), **judgments, spacing_models=models, refit_active=True, spacing_active=active)


def compare(view, rows, *, spacing=True, capital=100000, schedule=None, detail=0, **options):
    costs = {name: _terms(view, None, capital, i) for i, name in enumerate(("normal", "doubled"), 1)}
    return compare_accounts(view, tuple(rows) if schedule is None else schedule, {"swing": rows}, {"swing": 15},
                            costs, capital, FundingOptions(**options), detail, set(),
                            training_spacing=spacing, recover_sales=not spacing)


class SpacingAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = market(fixture(count=285))
        cls.rows = {252: [vote(cls.view, 252, refit=False)],
                    269: [vote(cls.view, 269, refit=True, spaced=False)]}

    def test_distinct_accounts_and_exact_reconciliation_leave_original_books_unchanged(self):
        baseline = compare(self.view, self.rows, spacing=False)
        self.assertNotIn("training_spacing", baseline)
        reserve = Account.reserve

        def frozen(account, view, offers, *args):
            for row in offers:
                self.assertTrue({"spacing_models", "refit_active", "spacing_active"}.isdisjoint(row))
            return reserve(account, view, offers, *args)

        with patch.object(Account, "reserve", frozen):
            result = compare(self.view, self.rows)
        self.assertTrue(result["training_spacing"] and result["recover_sales"])
        self.assertNotEqual(baseline["comparison_id"], result["comparison_id"])
        self.assertFalse(result["verified_accuracy"] or result["automatic_promotion"] or result["trading_authority"])
        self.assertEqual(len(result["scenarios"]), 2)
        for before, case in zip(baseline["scenarios"], result["scenarios"], strict=True):
            self.assertEqual(before, {key: case[key] for key in before})
            for name, completed in (("refit", 1), ("delayed", 2), ("spaced", 1)):
                self.assertEqual(case[name]["sales"]["completed"], completed)
                self.assertEqual(case["spacing_matches"][name]["completed"], completed)
                self.assertEqual(case[name]["last_events"], [])
            self.assertEqual(case["delayed_vs_refit"]["added"]["completed"], 1)
            self.assertEqual(case["spaced_vs_delayed"]["removed"]["completed"], 1)
            direct = case["spaced_vs_refit"]
            self.assertEqual(direct["shared_after"]["completed"], 0)
            self.assertEqual((direct["added"]["completed"], direct["removed"]["completed"]), (1, 1))
            effects = case["spacing_attribution"]
            self.assertTrue(effects["reconciled"])
            self.assertEqual(Fraction(effects["spaced_minus_refit"]),
                             Fraction(effects["delayed_minus_refit"]) + Fraction(effects["spaced_minus_delayed"]))
            for pair in ("delayed_vs_refit", "spaced_vs_delayed", "spaced_vs_refit"):
                self.assertEqual(case[pair]["net_change"], float(effects[pair.replace("_vs_", "_minus_")]))
                self.assertIn("no_higher_drawdown", case[pair]["checks"])
        json.dumps(result, allow_nan=False)

    def test_small_cash_change_survives_identical_displayed_ending_balances(self):
        data = fixture(unit_scale=1e-9, count=268)
        view = market(data)
        rows = {252: [vote(view, 252, refit=False)]}
        for case in compare(view, rows, capital=10**15)["scenarios"]:
            self.assertEqual(case["delayed"]["ending_cash"], case["refit"]["ending_cash"])
            effects = case["spacing_attribution"]
            self.assertNotEqual(effects["delayed_minus_refit"], "0")
            self.assertEqual(effects["spaced_minus_delayed"], "0")
            self.assertEqual(effects["delayed_minus_refit"], effects["spaced_minus_refit"])
            self.assertEqual(float(effects["delayed_minus_refit"]), case["delayed"]["sales"]["net_pnl"])

    def test_unvalued_spaced_lot_does_not_truncate_the_other_two_accounts(self):
        data = fixture(count=268)
        data["bars"][2 * 254]["received_at"] = data["sessions"][255]["open"]
        view = market(data)
        for case in compare(view, {252: [vote(view, 252, refit=False, spaced=True)]})["scenarios"]:
            self.assertTrue(case["refit"]["complete"] and case["delayed"]["complete"])
            self.assertEqual(case["spaced"]["halt"]["reason"], "missing_session")
            self.assertIsNone(case["spacing_attribution"])
            self.assertIsNone(case["spaced_vs_refit"])
            self.assertIsNone(case["spaced_vs_delayed"])
            self.assertEqual(case["delayed_vs_refit"]["net_change"], 0)
            self.assertEqual(case["delayed_last_common_close"]["date"], case["due"])
            for key in ("spaced_last_common_close", "spaced_vs_refit_last_common_close"):
                self.assertEqual(case[key]["date"], str(view.sessions[253]))

    def test_all_variants_and_signal_cohorts_reset_cash_and_keep_the_original_filter(self):
        rows = dict(self.rows)
        rows[269] = [vote(self.view, 269, original=False, refit=True, spaced=True)]
        cases = compare(self.view, rows, split_on=self.view.sessions[269], grid=True)["scenarios"]
        self.assertEqual(len(cases), 24)
        for case in cases:
            self.assertTrue(case["spacing_attribution"]["reconciled"])
            if case["cohort"] == "later":
                for name in ("refit", "spaced", "delayed"):
                    self.assertEqual(case[name]["reasons"], {"original_rejection": 1})
                    self.assertEqual(case[name]["ending_cash"], 100000)
                self.assertIsNone(case["spaced_vs_refit"]["checks"]["positive_net"])
            else:
                self.assertEqual(case["refit"]["reasons"], {"refit_veto": 1})
                self.assertEqual(case["spaced"]["reserved"], 1)

    def test_unknown_or_pending_dates_cannot_supply_zero_changes(self):
        for result in (compare(self.view, {}, schedule=(252,)), compare(market(fixture(count=256)), {252: self.rows[252]})):
            for case in result["scenarios"]:
                self.assertIsNone(case["spacing_attribution"])
                self.assertIsNone(case["spaced_vs_refit"])
                self.assertFalse(case["spaced"]["complete"])

    def test_votes_are_validated_even_on_an_original_rejection(self):
        row = vote(self.view, 252, original=False, refit=True, spaced=True)
        for change in ({"spaced": "keep"}, {"delayed": "below_prior"}, {"spacing_models": None},
                       {"spacing_active": 1}, {"refit_active": False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                compare(self.view, {252: [dict(row, **change)]})
        with self.assertRaises(ValueError):
            compare(self.view, {252: [row, dict(row, rank=2)]})
        with self.assertRaises(ValueError):
            compare(self.view, self.rows, spacing=1)
