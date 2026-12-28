"""Fictional stock lists where charging more changes *which* order fills."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


class ProposalCashTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=270)
        self.view = market(self.data)
        self.a = offer(self.view, 252)
        self.b = offer(self.view, 253)

    def test_different_purchases_under_stress_keep_the_same_original_denominator(self):
        self.data["cost_bps"] = 80
        self.data["bars"][253 * 2]["volume"] = 7800
        view = market(self.data)
        batches = {i: [offer(view, i)] for i in (252, 254)}
        report = compare(view, batches, detail=0)
        json.dumps(report, allow_nan=False)
        cash, = report["proposal_cash"]
        self.assertEqual(cash["ranks"], 2)
        self.assertEqual(cash["accounts"].keys(), {"original", "confirmed"})
        self.assertEqual(cash["accounts"]["original"], cash["accounts"]["confirmed"])
        pair = cash["accounts"]["original"]
        normal, doubled = pair["normal"], pair["doubled"]
        self.assertEqual(normal, {"skipped": 0, "reserved": 2, "unfilled": 1, "completed": 1,
                                  "net": 20.8506912, "per_order": 10.4253456, "per_sale": 20.8506912,
                                  "per_rank": 10.4253456, "per_date": 10.4253456})
        self.assertEqual(doubled, {"skipped": 1, "reserved": 1, "unfilled": 0, "completed": 1,
                                   "net": -67.7452464, "per_order": -67.7452464, "per_sale": -67.7452464,
                                   "per_rank": -33.8726232, "per_date": -33.8726232})
        self.assertEqual(pair["change_per_rank"], -44.2979688)
        self.assertEqual(report["proposal_cash"], compare(view, batches, detail=1)["proposal_cash"])

    def test_idle_account_and_empty_dates_cannot_manufacture_orders_or_wins(self):
        for first in ([], [dict(self.a, original="below_prior")]):
            result = compare(self.view, {252: first, 253: []})
            cash, = result["proposal_cash"]
            self.assertEqual((cash["ranks"], cash["planned_dates"]), (len(first), 2))
            pair = cash["accounts"]["original"]
            self.assertEqual(pair["change_per_rank"], 0 if first else None)
            for case in result["scenarios"]:
                self.assertIsNone(case["original"]["sales"]["net_win_rate_pct"])
                self.assertEqual(pair[case["costs"]], {"reserved": 0, "unfilled": 0, "skipped": len(first),
                    "completed": 0, "per_order": None, "per_sale": None, "per_date": 0,
                    "net": 0, "per_rank": 0 if first else None})

    def test_settled_refusal_has_an_order_but_no_realized_sale(self):
        self.data["bars"][253 * 2]["volume"] = 1000
        result = compare(market(self.data), {252: [self.a]})
        pair = result["proposal_cash"][0]["accounts"]["confirmed"]
        self.assertEqual(pair["normal"]["unfilled"], 1)
        self.assertEqual(pair["normal"]["per_order"], 0)
        self.assertIsNone(pair["normal"]["per_sale"])
        self.assertEqual(pair["change_per_rank"], 0)

    def test_cohort_grid_keeps_dates_and_uses_whole_scheduled_period(self):
        batches = {252: [self.a], 253: [], 254: [offer(self.view, 254)]}
        result = compare(self.view, batches, split_on=self.view.sessions[254], grid=True)
        groups = result["proposal_cash"]
        self.assertEqual(len({(g["cohort"], g["allocation"], g["stop"]) for g in groups}), 12)
        for group in groups:
            self.assertEqual(group["ranks"], 1)
            dates = 2 if group["cohort"] == "earlier" else 1
            self.assertEqual(group["planned_dates"], dates)
            for key in ("normal", "doubled"):
                account = group["accounts"]["original"][key]
                self.assertGreater(account["per_rank"], 0)
                self.assertEqual(account["per_date"], account["per_rank"] / dates)

    def test_interrupted_and_missing_windows_do_not_count_as_idle(self):
        for view, batches, extra, ranks in [
            (self.view, {252: [self.a]}, {"schedules": (252, 253)}, None),
            (self.view, {252: None}, {}, None),
            (market(self.data, 254), {252: [self.a]}, {}, 1),
        ]:
            cash, = compare(view, batches, **extra)["proposal_cash"]
            self.assertEqual(cash["ranks"], ranks)
            for pair in cash["accounts"].values():
                self.assertEqual(pair, {"normal": None, "doubled": None, "change_per_rank": None})

    def test_one_interruption_leaves_other_methods_intact(self):
        self.data["bars"][2 * 268]["received_at"] = self.data["sessions"][269]["open"]
        batches = {252: [dict(self.a, refit="below_half")], 253: [dict(self.b, refit="kept")]}
        cash, = compare(market(self.data), batches, recover_sales=True)["proposal_cash"]
        self.assertEqual(cash["ranks"], 2)
        self.assertIsNone(cash["accounts"]["refit"]["normal"])
        self.assertIsNone(cash["accounts"]["refit"]["change_per_rank"])
        for method in ("original", "confirmed"):
            self.assertLess(cash["accounts"][method]["change_per_rank"], 0)

    def test_refusal_can_be_known_when_smaller_stressed_position_cannot_be_valued(self):
        self.data["cost_bps"] = 80
        self.data["bars"][253 * 2]["volume"] = 7800
        self.data["bars"][254 * 2]["received_at"] = self.data["sessions"][255]["open"]
        view = market(self.data)
        cash, = compare(view, {252: [offer(view, 252)]})["proposal_cash"]
        pair = cash["accounts"]["original"]
        self.assertEqual(pair["normal"]["per_order"], 0)
        self.assertIsNone(pair["doubled"])
        self.assertIsNone(pair["change_per_rank"])

    def test_dropped_proposal_cannot_silently_reduce_the_denominator(self):
        with patch.object(Account, "reserve", return_value=None), self.assertRaisesRegex(ValueError, "rank"):
            compare(self.view, {252: [self.a]})

    def test_mislabeled_costs_cannot_form_a_stress_comparison(self):
        model = _terms(self.view, None, 100000, 1)
        for other in (model, replace(model, multiple=2, bps=model.bps + 1)):
            with self.assertRaisesRegex(ValueError, "matched"):
                compare_accounts(self.view, (252,), {"swing": {252: [self.a]}}, {"swing": 15},
                                 {"normal": model, "doubled": other}, 100000, FundingOptions(), 0, set())
