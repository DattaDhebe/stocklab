"""Synthetic paired forecasts spanning year-end, refusals and account interruptions."""

import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_allocation import allocate
from stock_pick_lab.horizon_funding import (
    FundingOptions,
    _account_checks,
    compare_accounts,
)
from stock_pick_lab.horizon_sale import replay_sale
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def costs(view):
    return {name: _terms(view, None, 100000, stress) for stress, name in enumerate(("normal", "doubled"), 1)}


def candidate(view, index, length=15, original="kept", refit="kept", feedback="kept"):
    row = dict(offer(view, index, original=original), refit=refit, feedback=feedback)
    models = {
        name: {"gross": Decimal(".1"), "sale_rise": Decimal(".8"),
               "profit": Decimal(".7" if name == "feedback" else ".6") if row[name] == "kept" else Decimal(".3"),
               "judgment": row[name]} for name in ("original", "refit", "feedback")
    }
    period = view.sessions[index + 1:index + 1 + length]
    isolated = None
    if len(period) == length:
        isolated = {k: replay_sale(view, row, view.sessions[index], period, term, 100000, row["levels"])
                    for k, term in costs(view).items()}
    return dict(row, feedback_models=models if original != "abstained" else None, isolated=isolated)


def comparison(view, batch, *, detail=0, enabled=True, opts=None, schedule=None, positional=None):
    lengths, offers = {"swing": 15}, {"swing": batch}
    if positional is not None:
        lengths["positional"], offers["positional"] = 90, positional
    return compare_accounts(view, schedule or tuple(batch), offers, lengths, costs(view), 100000,
                            opts or FundingOptions(), detail, set(), recover_sales=not enabled,
                            positive_feedback=enabled)


class FundedMatchTests(TestCase):
    def setUp(self):
        self.data = fixture(count=282)
        self.view = market(self.data)

    def test_every_stage_compares_same_completed_sales_for_rise_and_profit(self):
        self.data["cost_bps"] = 200
        self.data["bars"][2*268].update(close=124.5, low=124)
        view = market(self.data)
        up = candidate(view, 252)
        down = candidate(view, 253, refit="below_half", feedback="below_half")
        abstain = candidate(view, 254, original="abstained", refit="abstained", feedback="abstained")
        up["feedback_models"]["feedback"].update(sale_rise=Decimal(".5"), profit=Decimal(".5"))
        for name in ("refit", "feedback"):
            down["feedback_models"][name]["sale_rise"] = Decimal(".49999999999999999999")
        self.assertTrue(up["isolated"]["normal"]["sale_rise"])
        self.assertFalse(up["isolated"]["normal"]["win"])
        self.assertFalse(down["isolated"]["normal"]["sale_rise"])
        case = comparison(view, {252: [up], 253: [down], 254: [abstain]})["scenarios"][0]
        sample = case["funded_matches"]["all"]
        pool = sample["full_pool"]
        self.assertEqual((pool["completed"], pool["scored"], pool["completed_without_model"]), (3, 2, 1))
        self.assertEqual(pool["unscored"], 1)
        self.assertEqual(pool["always_no_rise_accuracy_pct"], 50)
        self.assertEqual(sample["positive"]["scored"], 2)
        self.assertEqual(sample["positive"]["models"], pool["models"])
        self.assertEqual(pool["models"]["original"]["sale_rise"]["precision"], .5)
        for name in ("refit", "feedback"):
            self.assertEqual(pool["models"][name]["sale_rise"]["accuracy_pct"], 100)
            self.assertEqual(pool["models"][name]["sale_rise"]["positive_calls"], 1)
            self.assertEqual(pool["models"][name]["profit"]["accuracy_pct"], 50)
            for stage in ("agreed", "issuer_clear", "reserved", "bought", "completed"):
                report = sample[name][stage]
                self.assertEqual((report["scored"], report["unscored"]), (1, 0))
                self.assertEqual(report["always_no_rise_accuracy_pct"], 0)
                for model in ("original", "refit", "feedback"):
                    metrics = report["models"][model]
                    self.assertEqual(metrics["sale_rise"]["correct_positive_calls"], 1)
                    self.assertEqual(metrics["sale_rise"]["precision"], 1)
                    self.assertEqual(metrics["profit"]["accuracy_pct"], 0)

    def test_original_ranks_and_outcomes_are_kept_out_of_allocation(self):
        batches = {252: [candidate(self.view, 252, refit="below_prior")],
                   253: [candidate(self.view, 253, feedback="below_prior")],
                   254: [candidate(self.view, 254, original="below_prior")]}
        control = comparison(self.view, batches, enabled=False)
        self.assertNotIn("positive_feedback", control)

        def inspect(view, rows, *args, **kwargs):
            for row in rows:
                self.assertNotIn("isolated", row)
                self.assertNotIn("feedback_models", row)
                self.assertEqual(row["expected_gross"], .1)
            return allocate(view, rows, *args, **kwargs)

        with patch("stock_pick_lab.horizon_account.allocate", inspect):
            report = comparison(self.view, batches)
        self.assertTrue(report["positive_feedback"] and report["recover_sales"])
        self.assertFalse(report["automatic_promotion"] or report["verified_accuracy"] or report["trading_authority"])
        json.dumps(report, allow_nan=False)
        detailed = comparison(self.view, batches, detail=10)
        self.assertEqual(detailed["comparison_id"], report["comparison_id"])
        self.assertNotEqual(report["comparison_id"], control["comparison_id"])
        for old, new, full in zip(control["scenarios"], report["scenarios"], detailed["scenarios"], strict=True):
            self.assertEqual({k: new[k] for k in old}, old)
            self.assertEqual(new["funded_matches"], full["funded_matches"])
            self.assertEqual(new["feedback"]["reasons"], {"feedback_veto": 1, "original_rejection": 1})
            self.assertEqual(new["feedback_last_common_close"]["date"], new["due"])
            change = new["feedback_vs_refit"]
            self.assertEqual((change["added"]["completed"], change["removed"]["completed"]), (1, 1))
            self.assertAlmostEqual(change["net_change"], new["feedback"]["ending_cash"] - new["refit"]["ending_cash"])
            sample = new["funded_matches"]["all"]
            self.assertEqual((sample["full_pool"]["offers"], sample["positive"]["offers"]), (3, 2))
            for name in ("refit", "feedback"):
                arm = sample[name]
                for stage in ("agreed", "issuer_clear", "reserved", "bought", "completed"):
                    self.assertEqual(arm[stage]["offers"], 1)
                self.assertEqual(arm["matched"]["completed"], 1)
                self.assertEqual(arm["matched"]["changed"]["quantity"], 1)
                self.assertEqual(arm["matched"]["changed"]["charges"], 1)
                self.assertEqual(arm["matched"]["changed"]["exit"], 0)
                effect = arm["matched"]
                self.assertAlmostEqual(effect["gross_size_effect"] + effect["gross_price_and_income_effect"]
                                       - effect["charges_change"], effect["net_change"])
                self.assertAlmostEqual(effect["gross_price_and_income_effect"], 0)
                self.assertEqual(arm["funded"]["completed"], 1)
                self.assertEqual(arm["funded"]["net_pnl"], new[name]["sales"]["net_pnl"])
                for m, expected in (("refit", .16), ("feedback", .09)):
                    scores = arm["funded"]["models"][m]
                    # The other model vetoed this very purchase at 0.3.
                    self.assertAlmostEqual(scores["profit"]["brier"], expected if m == name else .49)
                    self.assertEqual(scores["sale_rise"]["always_negative_accuracy_pct"], 0)

    def test_year_is_signal_year_even_when_exit_or_competing_offer_is_later(self):
        following = next(i for i, day in enumerate(self.view.sessions) if day.year == 2026)
        batches = {i: [candidate(self.view, i)] for i in (following - 1, following)}
        case = comparison(self.view, batches)["scenarios"][0]
        years = case["funded_matches"]["by_signal_year"]
        self.assertEqual(years["2025"]["feedback"]["completed"]["offers"], 1)
        self.assertEqual(years["2026"]["feedback"]["refusals"], {"duplicate_ticker": 1})
        self.assertEqual(years["2026"]["feedback"]["funded"]["completed"], 0)
        self.assertEqual(case["feedback_vs_refit"]["checks"]["higher_net"], False)
        self.assertIsNone(case["feedback_vs_refit"]["checks"]["profit_factor_above_1_5"])

    def test_refused_purchase_and_abstention_do_not_count_as_funded_outcomes(self):
        self.data["bars"][2*253].update(open=132, high=133)
        view = market(self.data)
        abstain = candidate(view, 253, original="abstained", refit="abstained", feedback="abstained")
        case = comparison(view, {252: [candidate(view, 252)], 253: [abstain]})["scenarios"][0]
        sample = case["funded_matches"]["all"]
        self.assertEqual(sample["abstained"], 1)
        self.assertEqual(sample["full_pool"]["unfilled"], 1)
        self.assertEqual(sample["feedback"]["reserved"]["offers"], 1)
        self.assertEqual(sample["feedback"]["refusals"], {"open_gap": 1, "original_rejection": 1})
        self.assertIsNone(sample["feedback"]["matched"]["net_change"])
        self.assertIsNone(case["feedback_vs_refit"]["checks"]["positive_net"])

    def test_original_and_feedback_have_independent_halts_and_unknown_offers_stay_visible(self):
        self.data["bars"][254*2]["received_at"] = self.data["sessions"][255]["open"]
        view = market(self.data)
        batches = {252: [candidate(view, 252, refit="below_prior")], 255: [candidate(view, 255)]}
        case = comparison(view, batches)["scenarios"][0]
        self.assertIsNone(case["feedback_vs_refit"])
        self.assertTrue(case["refit"]["complete"])
        self.assertEqual(case["feedback_last_common_close"]["date"], str(view.sessions[253]))
        arm = case["funded_matches"]["all"]["feedback"]
        self.assertEqual(arm["statuses"], {"unresolved": 1, "unreached": 1})
        self.assertEqual(arm["bought"]["offers"], 1)
        self.assertEqual(arm["funded"]["completed"], 0)
        self.assertEqual(case["funded_matches"]["all"]["full_pool"]["offers"], 2)
        pending = market(self.data, 252)
        case = comparison(pending, {252: [candidate(pending, 252)]})["scenarios"][0]
        self.assertIsNone(case["feedback_vs_refit"])
        self.assertEqual(case["funded_matches"]["all"]["feedback"]["statuses"], {"pending_order": 1})
        self.assertEqual(case["funded_matches"]["all"]["positive"]["pending"], 1)
        gap = comparison(self.view, {252: []}, schedule=(252, 253))["scenarios"][0]
        self.assertEqual(gap["funded_matches"]["all"]["missing_dates"], {"missing_reservation": 1})
        self.assertIsNone(gap["feedback_vs_refit"])

    def test_refusal_in_isolation_does_not_hide_a_smaller_funded_sale(self):
        self.data["bars"][2*253].update(volume=20000)
        view = market(self.data)
        row = candidate(view, 252)
        self.assertEqual(row["isolated"]["normal"]["status"], "unfilled")
        result = comparison(view, {252: [row]})
        for case in result["scenarios"]:
            arm = case["funded_matches"]["all"]["feedback"]
            self.assertEqual(arm["funded"]["completed"], 1)
            self.assertEqual(arm["matched"]["completed"], 0)
            self.assertEqual(arm["completed"]["unfilled"], 1)
            self.assertEqual(arm["completed"]["unscored"], 1)
            self.assertEqual(arm["completed"]["completed_without_model"], 0)
            self.assertIsNone(arm["completed"]["always_no_rise_accuracy_pct"])
            self.assertIsNone(arm["completed"]["models"]["original"]["sale_rise"]["precision"])
            self.assertIsNone(arm["completed"]["models"]["feedback"]["profit"]["accuracy_pct"])
            self.assertIsNone(arm["matched"]["net_change"])

    def test_full_grid_keeps_primary_path_and_aligns_notices_to_the_original_date(self):
        data = fixture(count=346)
        view = market(data)
        batches = {n: {i: [candidate(view, i, n)] for i in (252, 253)} for n in (15, 90)}
        with TemporaryDirectory() as td:
            path = Path(td) / "notices.json"
            stamp = data["sessions"][252]["open"]
            note = {"id": "one", "ticker": "XNAS:007.A", "issuer": "CITY", "published_at": stamp,
                    "received_at": stamp, "through": str(view.sessions[257])}
            header = {k: data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(header, format=1, notices=[note])))
            options = FundingOptions(grid=True, notices=path, split_on=view.sessions[253])
            result = comparison(view, batches[15], positional=batches[90], opts=options)
        self.assertEqual(len(result["scenarios"]), 96)
        for case in result["scenarios"]:
            self.assertEqual(case["feedback"], case["refit"])
            self.assertEqual(case["feedback_vs_refit"]["net_change"], 0)
            self.assertEqual(case["feedback_last_common_close"]["date"], case["due"])
            primary = case["allocation"] == "rank" and case["stop"] == "standard" and case["review"] == "first_close"
            self.assertEqual("funded_matches" in case, primary)
            if primary:
                arm = case["funded_matches"]["all"]["feedback"]
                if case["cohort"] == "earlier":
                    self.assertEqual(arm["matched"]["changed"]["reason"], 1)
                    self.assertEqual(arm["matched"]["changed"]["exit"], 1)
                else:
                    self.assertEqual(arm["agreed"]["offers"], 1)
                    self.assertEqual(arm["issuer_clear"]["offers"], 0)
                    self.assertEqual(arm["refusals"], {"issuer_notice": 1})

    def test_invalid_feedback_or_duplicate_offer_cannot_be_hidden_by_rejection(self):
        row = candidate(self.view, 252, original="below_prior")
        with self.assertRaises(ValueError):
            comparison(self.view, {252: [row]}, enabled=1)
        for rows in ([dict(row, feedback="unknown")], [dict(row, feedback_models=None)],
                     [dict(row, isolated={})], [row, dict(row, rank=2)]):
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                comparison(self.view, {252: rows})

    def test_swapped_isolated_offers_and_unreconciled_charges_cannot_match(self):
        row = candidate(self.view, 252)
        following = candidate(self.view, 253)
        with self.assertRaises(ValueError):
            comparison(self.view, {252: [dict(row, isolated=following["isolated"])]})
        row["isolated"]["normal"]["sale_labels"]["charges"] = "0"
        with self.assertRaises(ValueError):
            comparison(self.view, {252: [row]})

    def test_check_strict_profit_factor_and_cash_before_display_rounding(self):
        before = SimpleNamespace(cash=Decimal("10.5"), drawdown=Decimal(".1"))
        after = SimpleNamespace(cash=Decimal("10.50000000000000000001"), initial=Decimal(10),
                                drawdown=Decimal(".10000000000000000001"),
                                sales=[{"net_pnl": Decimal("1.50000000000000000001")}, {"net_pnl": Decimal(-1)}])
        checks = _account_checks(before, after, require_sales=True)
        self.assertTrue(checks["higher_net"] and checks["positive_net"] and checks["profit_factor_above_1_5"])
        self.assertFalse(checks["no_higher_drawdown"])
        after.sales[0]["net_pnl"] = Decimal("1.5")
        after.cash = before.cash
        self.assertFalse(_account_checks(before, after, require_sales=True)["profit_factor_above_1_5"])
