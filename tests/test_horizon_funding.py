"""Fictional funded paths with one standing position and a later competing signal."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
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


def compare(view, batches, *, schedules=None, cutoff_dates=(), detail=10, **kwargs):
    terms = {name: _terms(view, None, 100000, j) for j, name in enumerate(("normal", "doubled"), 1)}
    return compare_accounts(view, tuple(batches) if schedules is None else schedules, {"swing": batches},
                            {"swing": 15}, terms, 100000, FundingOptions(**kwargs), detail, set(cutoff_dates))


class SharedAccountTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=270)
        self.view = market(self.data)
        self.a, self.b = offer(self.view, 252), offer(self.view, 253)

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
