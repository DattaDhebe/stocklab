"""Fictional funded paths with one standing position and a later competing signal."""

import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.research import protection_levels
from tests.test_evidence import fixture


def market(data, cutoff=-1):
    day = date.fromisoformat(data["sessions"][cutoff]["date"])
    return Evidence(_Manifest(data), day, None).market(selector="full")


def offer(view, i, *, original="kept", score="kept"):
    row, = view.candidates(i)
    assert row["status"] == "WATCH", row["reasons"]
    bars = view.signal_series(i)[row["ticker"]]
    levels = protection_levels([bars[d] for d in view.sessions[i - 14:i + 1]], 3)
    return dict(row, rank=1, levels=levels, original=original, score=score, expected_gross=.1)


def compare(view, batches, *, schedules=None, cutoff_dates=(), detail=10, peer_momentum=False,
            recover_sales=False, **kwargs):
    terms = {name: _terms(view, None, 100000, j) for j, name in enumerate(("normal", "doubled"), 1)}
    return compare_accounts(view, tuple(batches) if schedules is None else schedules, {"swing": batches},
                            {"swing": 15}, terms, 100000, FundingOptions(**kwargs), detail, set(cutoff_dates),
                            peer_momentum=peer_momentum, recover_sales=recover_sales)


class SharedAccountTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=270)
        self.view = market(self.data)
        self.a, self.b = offer(self.view, 252), offer(self.view, 253)

    def test_refit_is_a_separate_veto_without_changing_the_existing_comparisons(self):
        first = dict(self.a, rank=2, score="below_prior", refit="kept", market="kept", peers="below_half")
        second = dict(self.b, refit="abstained", market="below_half", peers="kept")
        rejected = dict(offer(self.view, 254), original="at_prior", refit="kept", market="kept", peers="kept")
        batches = {252: [first], 253: [second], 254: [rejected]}
        control = compare(self.view, batches, peer_momentum=True)
        self.assertNotIn("recover_sales", control)
        self.assertNotIn("refit", control["scenarios"][0])
        self.assertNotIn("refit_last_common_close", control["scenarios"][0])
        result = compare(self.view, batches, peer_momentum=True, recover_sales=True)
        self.assertTrue(result["recover_sales"])
        json.dumps(result, allow_nan=False)
        self.assertNotEqual(control["comparison_id"], result["comparison_id"])
        hidden = compare(self.view, batches, peer_momentum=True, recover_sales=True, detail=0)
        self.assertEqual(hidden["comparison_id"], result["comparison_id"])
        for case, old in zip(result["scenarios"], control["scenarios"], strict=True):
            self.assertEqual({k: case[k] for k in old}, old)
            base, refit = case["confirmed"], case["refit"]
            self.assertEqual(refit["reasons"], {"refit_veto": 1, "original_rejection": 1})
            self.assertEqual(refit["last_events"][0]["rank"], 2)
            self.assertEqual(refit["last_events"][0]["expected_gross"], first["expected_gross"])
            self.assertEqual(refit["sales"]["completed"], 1)
            self.assertEqual(refit["ending_cash"], case["original"]["ending_cash"])
            self.assertGreater(refit["mean_exposure_pct"], 0)
            self.assertAlmostEqual(refit["excess_vs_benchmark_pp"], refit["return_pct"] - case["benchmark_return_pct"])
            pair = case["refit_vs_confirmed"]
            self.assertEqual((pair["added"]["completed"], pair["removed"]["completed"]), (1, 1))
            self.assertAlmostEqual(pair["net_change"], refit["ending_cash"] - base["ending_cash"])
            self.assertAlmostEqual(pair["return_change_pp"], refit["return_pct"] - base["return_pct"])
            self.assertAlmostEqual(pair["max_drawdown_change_pp"],
                                   refit["max_drawdown_pct"] - base["max_drawdown_pct"])
            last = case["refit_last_common_close"]
            self.assertEqual(last["date"], case["due"])
            self.assertEqual(last["confirmed"], case["last_common_close"]["confirmed"])
            self.assertEqual(last["refit"]["equity"], refit["ending_cash"])
        first["refit"] = "below_half"
        changed = compare(self.view, batches, peer_momentum=True, recover_sales=True)
        self.assertNotEqual(changed["comparison_id"], result["comparison_id"])

    def test_refit_unresolved_sale_cannot_block_the_original_pair_or_release_a_partial_change(self):
        # Only the refit account admits the second offer and holds it through day 268.
        self.data["bars"][2 * 268]["received_at"] = self.data["sessions"][269]["open"]
        view = market(self.data)
        batches = {252: [dict(self.a, refit="below_half")], 253: [dict(self.b, refit="kept")]}
        for case in compare(view, batches, recover_sales=True)["scenarios"]:
            self.assertTrue(case["complete"])
            self.assertIsNotNone(case["difference"])
            self.assertEqual(case["last_common_close"]["date"], self.data["sessions"][268]["date"])
            self.assertEqual(case["refit_last_common_close"]["date"], self.data["sessions"][267]["date"])
            self.assertEqual(case["refit"]["unresolved"], 1)
            self.assertIsNone(case["refit"]["concentration"])
            self.assertIsNotNone(case["confirmed"]["concentration"])
            self.assertIsNone(case["refit"]["ending_cash"])
            self.assertIsNone(case["refit_vs_confirmed"])

    def test_both_confirmations_can_finish_after_an_original_only_halt(self):
        self.data["bars"][254 * 2]["received_at"] = self.data["sessions"][255]["open"]
        view = market(self.data)
        batches = {252: [dict(self.a, score="below_prior", refit="profit_above_sale_rise")]}
        for case in compare(view, batches, recover_sales=True)["scenarios"]:
            self.assertIsNone(case["difference"])
            self.assertEqual(case["last_common_close"]["date"], self.data["sessions"][253]["date"])
            last = case["last_common_close"]
            self.assertGreater(last["original"]["max_drawdown_pct"], 0)
            self.assertIsNone(case["original"]["max_drawdown_pct"])
            self.assertEqual(case["original"]["observed_drawdown"], {
                "closes": 2, "through": last["date"], "worst_date": last["date"],
                "max_drawdown_pct": last["original"]["max_drawdown_pct"],
            })
            self.assertEqual(case["confirmed"]["observed_drawdown"], {
                "closes": 16, "through": case["due"], "worst_date": None, "max_drawdown_pct": 0,
            })
            self.assertEqual(case["refit_last_common_close"]["date"], case["due"])
            self.assertEqual(case["refit_vs_confirmed"]["net_change"], 0)
            self.assertIsNone(case["refit"]["sales"]["net_win_rate_pct"])

    def test_refit_cannot_change_the_cost_hurdle_or_bypass_missing_or_pending_signals(self):
        batches = {252: [dict(self.a, refit="kept", expected_gross=0, refit_gross=.25)]}
        for case in compare(self.view, batches, recover_sales=True)["scenarios"]:
            self.assertEqual(case["refit"]["reasons"], {"cost_hurdle": 1})
        for view, schedule in ((market(self.data, 255), (252,)), (self.view, (252, 253))):
            for case in compare(view, batches, recover_sales=True, schedules=schedule)["scenarios"]:
                self.assertIsNone(case["refit_vs_confirmed"])
                self.assertIsNone(case["refit"]["ending_cash"])
                self.assertIsNone(case["refit"]["max_drawdown_pct"])

    def test_refit_requires_valid_original_ranks_and_explicit_decisions_even_on_rejections(self):
        rejected = dict(self.a, original="below_prior", refit="kept")
        with self.assertRaises(ValueError):
            compare(self.view, {252: [rejected]}, recover_sales=1)
        for invalid in (self.a, dict(rejected, rank=4), dict(rejected, refit=""), dict(rejected, refit=None),
                        dict(rejected, refit="keep"), dict(rejected, refit=True), dict(rejected, score="missing"),
                        dict(rejected, original="recovered")):
            with self.subTest(invalid=invalid.get("refit")), self.assertRaises(ValueError):
                compare(self.view, {252: [invalid]}, recover_sales=True)
        with self.assertRaises(ValueError):
            compare(self.view, {252: [rejected, rejected]}, recover_sales=True)

    def test_refit_and_confirmed_share_issuer_review_timing_in_both_horizon_grids(self):
        view = market(fixture(count=345))
        terms = {key: _terms(view, None, 100000, j) for j, key in enumerate(("normal", "doubled"), 1)}
        batches = {i: [dict(offer(view, i), refit="kept")] for i in (252, 253)}
        periods = {"swing": 15, "positional": 90}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            available = self.data["sessions"][252]["open"]
            note = {"id": "warning", "ticker": self.a["ticker"], "issuer": self.a["issuer"],
                    "published_at": available, "received_at": available, "through": str(view.sessions[257])}
            header = {k: self.data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(header, format=1, notices=[note])))
            options = FundingOptions(notices=path, split_on=view.sessions[253], grid=True)
            result = compare_accounts(view, tuple(batches), dict.fromkeys(periods, batches), periods, terms,
                                      100000, options, 5, set(), recover_sales=True)
        self.assertEqual(len(result["scenarios"]), 96)
        for case in result["scenarios"]:
            self.assertEqual(case["refit"], case["confirmed"])
            self.assertEqual(case["refit_vs_confirmed"]["net_change"], 0)
            self.assertEqual(case["refit_vs_confirmed"]["max_drawdown_change_pp"], 0)
            self.assertEqual(case["refit_last_common_close"]["date"], case["due"])
            if case["cohort"] == "earlier":
                self.assertEqual(case["refit"]["sales"]["exit_counts"], {"issuer_notice_exit": 1})
            elif case["review"] == "first_close":
                self.assertEqual(case["refit"]["reasons"], {"issuer_notice": 1})
            else:
                self.assertEqual(case["refit"]["reserved"], 1)

    def test_completed_events_reconcile_income_once_without_changing_lot_cash(self):
        dates = self.data["sessions"]
        issuer = {"ticker": self.a["ticker"], "issuer": self.a["issuer"]}
        self.data["actions"] = [
            dict(issuer, kind="split", numerator=2, denominator=1, known_at=dates[253]["decision"],
                 ex_date=dates[254]["date"]),
            dict(issuer, kind="dividend", amount=4, known_at=dates[254]["decision"], ex_date=dates[255]["date"],
                 pay_date=dates[255]["date"], settled_at=dates[255]["close"]),
        ]
        self.data["bars"][254 * 2].update(open=62.7, high=63, low=62.5, close=62.7)
        self.data["bars"][255 * 2].update(open=59, high=62, low=58.5, close=60)
        row = dict(self.a, market="kept", peers="kept")
        view = market(self.data)
        report = compare(view, {252: [row]}, peer_momentum=True)
        self.assertEqual(report["comparison_id"],
                         compare(view, {252: [row]}, peer_momentum=True, detail=0)["comparison_id"])
        for case in report["scenarios"]:
            for name in ("original", "confirmed", "market", "peers"):
                book = case[name]
                reserve, entry, sale = book["last_events"]
                self.assertNotIn("sale_labels", reserve)
                self.assertNotIn("sale_labels", entry)
                self.assertEqual(sale["status"], "completed")
                labels = sale["sale_labels"]
                self.assertFalse(labels["price_rise"])
                self.assertEqual(labels["price"]["result"], "loss")
                self.assertEqual(labels["economic"]["result"], "win")
                gross = Decimal(labels["gross_price_pnl"])
                income = Decimal(labels["settled_income"])
                net = Decimal(labels["economic"]["net_pnl"])
                self.assertEqual(income, 2 * entry["quantity"] * 4)
                self.assertEqual(float(gross + income), book["sales"]["gross_pnl"])
                self.assertEqual(float(net), sale["net_pnl"])
                self.assertEqual(float(net + 100000), book["ending_cash"])

    def test_edited_label_or_open_exposure_cannot_release_cash(self):
        advance = HorizonPosition.advance

        def forged(position, *args, **kwargs):
            result = advance(position, *args, **kwargs)
            if result["status"] == "completed":
                if mode == "label":
                    economic = result["sale_labels"]["economic"]
                    economic["net_pnl"] += "0" * 30 + "1"
                elif mode == "exposure":
                    position._value = Decimal(1)
                else:
                    result["held_quantity"] = 1
            return result

        for mode in ("label", "exposure", "shares"):
            with self.subTest(mode=mode), patch.object(HorizonPosition, "advance", forged), self.assertRaises(ValueError):
                compare(self.view, {252: [self.a]})

    def test_opt_in_models_can_admit_or_remove_only_within_the_original_ranks(self):
        first = dict(self.a, rank=3, original="below_prior", score="below_prior", market="kept", peers="below_half")
        second = dict(self.b, market="below_prior", peers="below_half")
        batches = {252: [first], 253: [second]}
        baseline = compare(self.view, batches)
        self.assertNotIn("peer_momentum", baseline)
        self.assertNotIn("market", baseline["scenarios"][0])
        result = compare(self.view, batches, peer_momentum=True)
        self.assertTrue(result["peer_momentum"])
        json.dumps(result, allow_nan=False)
        self.assertNotEqual(result["comparison_id"], baseline["comparison_id"])
        no_detail = compare(self.view, batches, detail=0, peer_momentum=True)
        self.assertEqual(result["comparison_id"], no_detail["comparison_id"])
        for case, control in zip(result["scenarios"], baseline["scenarios"], strict=True):
            self.assertEqual({k: case[k] for k in control}, control)
            self.assertEqual(case["market"]["reserved"], 1)
            self.assertEqual(case["peers"]["reserved"], 0)
            self.assertEqual(case["market"]["last_events"][0]["rank"], 3)
            self.assertEqual(case["market"]["reasons"], {"market_rejection": 1})
            self.assertEqual(case["peers"]["reasons"], {"peers_rejection": 2})
            self.assertEqual(case["market_vs_original"]["removed"]["completed"], 1)
            self.assertEqual(case["market_vs_original"]["added"]["completed"], 1)
            for before, after in (("original", "market"), ("original", "peers"), ("market", "peers")):
                bridge = case[f"{after}_vs_{before}"]
                self.assertAlmostEqual(bridge["net_change"], case[after]["ending_cash"] - case[before]["ending_cash"])
        for name in ("market", "peers"):
            revised = {252: [first], 253: [dict(second, **{name: "kept"})]}
            updated = compare(self.view, revised, peer_momentum=True)
            self.assertNotEqual(updated["comparison_id"], result["comparison_id"])

    def test_halt_is_local_and_only_pairs_using_an_unresolved_account_are_withheld(self):
        self.data["bars"][254 * 2]["received_at"] = self.data["sessions"][255]["open"]
        view = market(self.data)
        for failed in ("original", "market", "peers"):
            row = dict(self.a, original="below_prior", market="below_prior", peers="below_prior", score="below_prior")
            row[failed] = "kept"
            batches = {252: [row]}
            case = compare(view, batches, peer_momentum=True)["scenarios"][0]
            baseline = compare(view, batches)["scenarios"][0]
            self.assertEqual({k: case[k] for k in baseline}, baseline)
            self.assertIsNone(case[failed]["ending_cash"])
            self.assertEqual(case[failed]["unresolved"], 1)
            for before, after in (("original", "market"), ("original", "peers"), ("market", "peers")):
                bridge = case[f"{after}_vs_{before}"]
                if failed in (before, after):
                    self.assertIsNone(bridge)
                else:
                    self.assertEqual(bridge["net_change"], 0)
                    self.assertIsNotNone(case[after]["excess_vs_benchmark_pp"])

    def test_original_cost_hurdle_and_missing_windows_apply_to_each_optional_account(self):
        row = dict(self.a, original="below_prior", market="kept", peers="kept", expected_gross=0)
        case = compare(self.view, {252: [row]}, peer_momentum=True)["scenarios"][0]
        for name in ("market", "peers"):
            self.assertEqual(case[name]["reasons"], {"cost_hurdle": 1})
        gap = compare(self.view, {252: [row]}, schedules=(252, 253), peer_momentum=True)["scenarios"][0]
        for name in ("market", "peers"):
            self.assertEqual(gap[name]["halt"]["reason"], "missing_reservation")
        self.assertIsNone(gap["peers_vs_market"])

    def test_peer_comparisons_require_explicit_judgments_and_original_ranks(self):
        row = dict(self.a, market="below_prior", peers="below_half", original="below_prior")
        with self.assertRaises(ValueError):
            compare(self.view, {252: [row]}, peer_momentum=1)
        for invalid in (self.a, dict(row, market=None), dict(row, peers=""), dict(row, rank=4)):
            with self.assertRaises(ValueError):
                compare(self.view, {252: [invalid]}, peer_momentum=True)

    def test_omission_permits_a_later_purchase_and_every_sale_reconciles(self):
        batches = {252: [dict(self.a, score="below_prior")], 253: [self.b]}
        result = compare(self.view, batches)
        self.assertEqual(len(result["scenarios"]), 2)
        for case in result["scenarios"]:
            original, confirmed = case["original"], case["confirmed"]
            self.assertTrue(case["complete"])
            self.assertEqual(original["reasons"]["duplicate_ticker"], 1)
            self.assertEqual(confirmed["reasons"]["confirmation_veto"], 1)
            self.assertEqual(case["difference"]["added"]["completed"], 1)
            self.assertEqual(case["difference"]["removed"]["completed"], 1)
            self.assertAlmostEqual(case["difference"]["net_change"],
                                   confirmed["ending_cash"] - original["ending_cash"])
            for account in (original, confirmed):
                self.assertEqual(account["sales"]["completed"], 1)
                self.assertEqual(account["considered"], 2)
                self.assertEqual(account["reserved"], 1)
                self.assertAlmostEqual(account["ending_cash"], 100000 + account["sales"]["net_pnl"])
                self.assertGreater(account["mean_exposure_pct"], 0)
                self.assertGreater(account["turnover_pct"], 0)
                self.assertIsNotNone(account["max_drawdown_pct"])
                self.assertIsNotNone(account["excess_vs_benchmark_pp"])
        self.assertEqual(result["comparison_id"], compare(self.view, batches, detail=0)["comparison_id"])
        json.dumps(result, allow_nan=False)

    def test_denied_original_cannot_be_resurrected_and_idle_cash_has_no_hit_rate(self):
        case = compare(self.view, {252: [dict(self.a, original="below_prior")]})["scenarios"][0]
        for key in ("original", "confirmed"):
            self.assertEqual(case[key]["ending_cash"], 100000)
            self.assertEqual(case[key]["reserved"], 0)
            self.assertEqual(case[key]["reasons"], {"original_rejection": 1})
            self.assertIsNone(case[key]["sales"]["net_win_rate_pct"])
            self.assertEqual(case[key]["max_drawdown_pct"], 0)

    def test_open_unobserved_missing_and_outside_calendar_never_become_zero_returns(self):
        for batches, opts in (({252: [self.a]}, {"schedules": (252, 253)}),
                              ({252: None}, {}), ({252: [self.a]}, {"schedules": (252, 253),
                                                                    "cutoff_dates": {str(self.view.sessions[253])}})):
            case = compare(self.view, batches, **opts)["scenarios"][0]
            self.assertIsNone(case["difference"])
            self.assertIsNone(case["original"]["ending_cash"])
            self.assertFalse(case["complete"])
        pending = compare(market(self.data, 255), {252: [self.a]})["scenarios"][0]
        self.assertFalse(pending["complete"])
        self.assertEqual(pending["original"]["open_positions"], 1)
        self.assertIsNone(pending["original"]["return_pct"])
        self.assertEqual(pending["last_common_close"]["date"], self.data["sessions"][255]["date"])

    def test_late_bar_cannot_repair_a_missing_valuation_or_rewrite_the_other_account(self):
        self.data["bars"][254 * 2]["received_at"] = self.data["sessions"][255]["open"]
        case = compare(market(self.data), {252: [dict(self.a, score="below_prior")]})["scenarios"][0]
        self.assertIsNone(case["difference"])
        self.assertEqual(case["original"]["halt"]["date"], self.data["sessions"][254]["date"])
        self.assertIsNone(case["original"]["ending_cash"])
        self.assertEqual(case["confirmed"]["ending_cash"], 100000)
        self.assertIsNotNone(case["confirmed"]["excess_vs_benchmark_pp"])
        self.assertIsNone(case["original"]["excess_vs_benchmark_pp"])
        self.assertEqual(case["last_common_close"]["date"], self.data["sessions"][253]["date"])
        self.assertEqual(case["original"]["unresolved"], 1)
        self.assertFalse(case["complete"])

    def test_issuer_review_and_grid_change_only_their_own_settlement_clock(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            publication = self.data["sessions"][252]["open"]
            note = {"id": "event", "ticker": self.a["ticker"], "issuer": self.a["issuer"],
                    "published_at": publication, "received_at": publication, "through": str(self.view.sessions[257])}
            body = {k: self.data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(body, format=1, notices=[note])))
            with self.assertRaisesRegex(ValueError, "split"):
                compare(self.view, {252: [self.a]}, split_on=self.view.sessions[252])
            result = compare(self.view, {252: [self.a], 253: [self.b]}, notices=path, grid=True,
                             split_on=self.view.sessions[253])
        self.assertEqual(len(result["scenarios"]), 48)
        for case in result["scenarios"]:
            a = case["original"]
            if case["cohort"] == "earlier":
                self.assertEqual(a["sales"]["exit_counts"], {"issuer_notice_exit": 1})
            elif case["review"] == "first_close":
                self.assertEqual(a["reserved"], 0)
            else:
                self.assertEqual(a["reserved"], 1)

    def test_gap_stop_and_adverse_stop_drawdown_are_measured_on_closing_equity(self):
        self.data["bars"][254 * 2].update(low=self.a["stop"] - 3)
        view = market(self.data)
        normal = compare(view, {252: [self.a]})["scenarios"][0]
        worse = compare(view, {252: [self.a]}, stop="adverse")["scenarios"][0]
        self.assertGreater(worse["original"]["max_drawdown_pct"], normal["original"]["max_drawdown_pct"])
        self.assertLess(worse["original"]["ending_cash"], normal["original"]["ending_cash"])
        self.assertEqual(worse["original"]["sales"]["exit_counts"], {"stop": 1})

    def test_missing_benchmark_day_does_not_become_matching_evidence(self):
        del self.data["bars"][254 * 2 + 1]
        result = compare(market(self.data), {252: [self.a]})["scenarios"][0]
        self.assertTrue(result["complete"])
        self.assertIsNone(result["benchmark_return_pct"])
        self.assertIsNone(result["original"]["excess_vs_benchmark_pp"])

    def test_damaged_benchmark_withholds_comparison_without_repricing_portfolios(self):
        expected = compare(self.view, {252: [self.a]})["scenarios"]
        prior = Evidence.market
        for index, changes in ((253, {"open": True}), (254, {"volume": 100000.5}),
                               (256, {"volume": 10**18}), (259, {}), (267, {"close": 1000})):
            def damaged(evidence, *args, index=index, changes=changes, **kwargs):
                view = prior(evidence, *args, **kwargs)
                key, day = view.benchmark, view.as_of
                if day == self.view.sessions[index]:
                    if changes:
                        view.series[key][day] = replace(view.series[key][day], **changes)
                    else:
                        del view.evidence.received[key][day]
                return view

            with self.subTest(index=index, changes=changes), patch.object(Evidence, "market", damaged):
                cases = compare(market(self.data), {252: [self.a]})["scenarios"]
                for case, before in zip(cases, expected, strict=True):
                    self.assertTrue(case["complete"])
                    self.assertIsNone(case["benchmark_return_pct"])
                    for strategy in ("original", "confirmed"):
                        self.assertEqual(case[strategy]["ending_cash"], before[strategy]["ending_cash"])
                        self.assertIsNone(case[strategy]["excess_vs_benchmark_pp"])

    def test_blocked_final_sale_explains_quantity_shortfall(self):
        self.data["bars"][267 * 2]["volume"] = 500
        case = compare(market(self.data), {252: [self.a]}, detail=0)["scenarios"][0]
        self.assertIsNone(case["difference"])
        halt = case["original"]["halt"]
        self.assertEqual(halt["reason"], "exit_capacity_or_limit")
        self.assertEqual(halt["attempt"]["blocked_by"], "volume")
        self.assertEqual(halt["attempt"]["available_shares"], 5)
        self.assertGreater(halt["attempt"]["required_shares"], halt["attempt"]["available_shares"])

    def test_cached_history_also_verifies_the_original_future_calendar(self):
        from stock_pick_lab.forecasts import prepare_forecasts
        from stock_pick_lab.history import load_forecast_history
        from stock_pick_lab.horizon_replay import replay_horizons
        from stock_pick_lab.horizons import fictional_models
        from stock_pick_lab.validation import _digest

        with TemporaryDirectory() as folder:
            book, models = Path(folder) / "book", Path(folder) / "models.json"
            data = fixture(count=345)
            view = market(data, 252)
            models.write_text(json.dumps(fictional_models(view.as_of)))
            plan = prepare_forecasts(view, book, 1, _digest(["example"]), view.as_of, .5, horizon_models=models)
            history = load_forecast_history(view, book, plan["study_id"])
            before = replay_horizons(view, history, funding=FundingOptions())
            self.assertTrue(all(not case["complete"] and case["due"] and case["last_common_close"] is None
                                for case in before["funded"]["scenarios"]))
            del data["sessions"][260]
            del data["bars"][520:522]
            revised = market(data, 252)
            self.assertEqual(view.evidence.input_id, revised.evidence.input_id)
            with self.assertRaisesRegex(ValueError, "calendar"):
                replay_horizons(revised, history, funding=FundingOptions())
