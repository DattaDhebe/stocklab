"""Synthetic integration of a historical RSI comparison with research-only cash paths."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.horizon_model import _measurements
from stock_pick_lab.horizon_replay import _ranked, replay_horizons
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def funded(view, batches, *, options=None, lengths=None, enabled=True):
    terms = {k: _terms(view, None, 100000, n) for n, k in enumerate(("normal", "doubled"), 1)}
    periods = lengths or {"swing": 15}
    return compare_accounts(view, tuple(batches), dict.fromkeys(periods, batches), periods, terms, 100000,
                            options or FundingOptions(), 5, set(), rsi_momentum=enabled)


class RsiReplayTests(unittest.TestCase):
    def demo(self, mode="horizon-replay"):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return run(parser().parse_args(["demo", "--market", "us", "--format", mode, "--output",
                                        str(Path(folder.name) / "demo")]))

    def replay(self, demo, *, day=None, **kwargs):
        view = load_evidence(demo["evidence"], date.fromisoformat(day or demo["as_of"])).market(selector="full")
        history = load_forecast_history(view, Path(demo["book"]), demo["study_id"])
        return replay_horizons(view, history, **kwargs)

    def test_signal_requires_whole_lookback_same_features_and_same_issuer(self):
        view = market(fixture(count=270))
        row = offer(view, 252)
        key = row["ticker"]
        measurement = _measurements(row)[0]
        ranked = SimpleNamespace(model_rank=1, issuer=row["issuer"],
                                 horizons={"swing": {"feature_id": measurement}, "positional": {"feature_id": measurement}})
        history = SimpleNamespace(_records={252: (None, {key: ranked})})
        panel = view.signal_series(252)
        for invalid in (dict(row, issuer="other"), dict(row, close=row["close"] + 1)):
            with self.assertRaises(ValueError):
                list(_ranked(view, history, 252, [invalid], {}))
        panel[key][view.sessions[5]] = panel[key][view.sessions[6]]
        with patch.object(view, "signal_series", return_value=panel), self.assertRaisesRegex(ValueError, "RSI history"):
            list(_ranked(view, history, 252, [row], {}))

    def test_optional_comparison_keeps_original_recovery_and_peers_intact(self):
        demo = self.demo("interrupted")
        files = {f: f.read_bytes() for f in Path(demo["book"]).iterdir()}
        common = {"peer_momentum": True, "funding": FundingOptions()}
        baseline = self.replay(demo, recover_sales=True, **common)
        result = self.replay(demo, rsi_momentum=True, **common)
        compact = self.replay(demo, rsi_momentum=True, detail_limit=0, **common)
        self.assertNotEqual(baseline["evidence_id"], result["evidence_id"])
        self.assertEqual(result["evidence_id"], compact["evidence_id"])
        self.assertEqual(result["funded"]["comparison_id"], compact["funded"]["comparison_id"])
        self.assertFalse(result["verified_accuracy"] or result["automatic_promotion"])
        json.dumps(result, allow_nan=False)
        for period in ("swing", "positional"):
            old, new = baseline[period], result[period]
            self.assertNotIn("rsi_momentum", old)
            self.assertEqual({k: new[k] for k in old}, old)
            section = new["rsi_momentum"]
            self.assertEqual(sum(section["feature_counts"].values()), old["mature"])
            self.assertEqual(section["comparison"], compact[period]["rsi_momentum"]["comparison"])
            self.assertFalse(compact[period]["rsi_momentum"]["last_projections"])
            self.assertFalse(compact[period]["rsi_momentum"]["details"])
            self.assertEqual(section["comparison"]["mature"], old["mature"])
            self.assertEqual(section["comparison"]["main"]["normal"]["completed"], 0)
            self.assertIsNone(section["comparison"]["normal"]["rsi_minus_refit"]["lower_profit_brier"])
            sample = section["comparison"]["normal"]
            expected = (100 * (sample["completed"] - sample["sale_rises"]) / sample["completed"]
                        if sample["completed"] else None)
            self.assertEqual(sample["no_rise_accuracy_pct"], expected)
            self.assertIsNone(section["comparison"]["main"]["normal"]["no_rise_accuracy_pct"])
            self.assertIsNone(section["comparison"]["follow_up"]["normal"]["models"]["rsi"]["profit"]["brier"])
            for cost in ("normal", "doubled"):
                sample = section["comparison"][cost]
                control = new["recovery"]["comparison"][cost]["expanded"]
                self.assertEqual(sample["raw_statuses"], control["raw_statuses"])
                self.assertEqual(sample["completed"], control["completed"])
                self.assertEqual(sample["models"]["rsi"], sample["models"]["refit"])
                for target in ("profit", "sale_rise"):
                    self.assertEqual(sample["models"]["refit"][target], control["models"]["refit"][target])
            for row in section["details"]:
                self.assertEqual(row["status"], "warmup_year")
                self.assertEqual(row["models"]["rsi"], row["models"]["original"])
                self.assertIsNotNone(row["indicator"]["change"])
        for case, old in zip(result["funded"]["scenarios"], baseline["funded"]["scenarios"], strict=True):
            self.assertEqual({k: case[k] for k in old}, old)
            self.assertEqual(case["rsi"], case["refit"])
        self.assertEqual(files, {f: f.read_bytes() for f in Path(demo["book"]).iterdir()})
        with self.assertRaises(ValueError):
            self.replay(demo, rsi_momentum=1)

    def test_pending_projection_uses_signal_closes_and_ignores_later_price_revisions(self):
        demo = self.demo()
        pending = self.replay(demo, rsi_momentum=True, day=demo["last_signal"])
        path = Path(demo["evidence"])
        data = json.loads(path.read_bytes())
        sample = pending["swing"]["rsi_momentum"]["last_projections"][0]
        bar = next(row for row in data["bars"] if row["date"] == demo["last_signal"]
                   and row["ticker"] == sample["ticker"])
        data["bars"].append(dict(bar, revision=1, withdrawn=True, received_at=data["sessions"][-1]["open"]))
        path.write_text(json.dumps(data))
        after = self.replay(demo, rsi_momentum=True)
        for period in ("swing", "positional"):
            first = pending[period]["rsi_momentum"]
            self.assertEqual(first["comparison"]["mature"], 0)
            self.assertEqual(first["last_projections"], after[period]["rsi_momentum"]["last_projections"])
            self.assertTrue(first["last_projections"])
            self.assertEqual(first["released_sales"], 0)
            self.assertFalse(first["details"])

    def test_grid_confirmation_only_vetoes_original_and_preserves_gross(self):
        data = fixture(count=345)
        view = market(data)
        row = dict(offer(view, 252), refit="below_prior", rsi="kept", rsi_gross=-.5)
        second = dict(offer(view, 253), refit="kept", rsi="below_half")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            body = {k: data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(body, format=1, notices=[])))
            opts = FundingOptions(grid=True, split_on=view.sessions[253], notices=path)
            result = funded(view, {252: [row], 253: [second]}, lengths={"swing": 15, "positional": 90}, options=opts)
        self.assertEqual(len(result["scenarios"]), 96)
        self.assertTrue(result["recover_sales"])
        for case in result["scenarios"]:
            first_cohort = case["cohort"] == "earlier"
            self.assertEqual(case["rsi"]["reserved"], int(first_cohort))
            self.assertEqual(case["refit"]["reserved"], int(not first_cohort))
            self.assertEqual(case["rsi_last_common_close"]["date"], case["due"])
            change = case["rsi_vs_refit"]
            self.assertAlmostEqual(change["net_change"], case["rsi"]["ending_cash"] - case["refit"]["ending_cash"])
            self.assertAlmostEqual(change["max_drawdown_change_pp"],
                                   case["rsi"]["max_drawdown_pct"] - case["refit"]["max_drawdown_pct"])
            self.assertEqual(change["checks"]["positive_net"], case["rsi"]["sales"]["net_pnl"] > 0)
            self.assertEqual(change["checks"]["higher_net"], change["net_change"] > 0)
            factor = case["rsi"]["sales"]["profit_factor"]
            self.assertEqual(change["checks"]["profit_factor_above_1_5"], factor > 1.5 if factor is not None else None)
            if not first_cohort:
                self.assertEqual(case["rsi"]["reasons"], {"rsi_veto": 1})
                self.assertIsNone(change["checks"]["positive_expectancy"])
        for why, extra in (("original_rejection", {"original": "below_prior"}), ("cost_hurdle", {"expected_gross": 0})):
            case = funded(view, {252: [dict(row, **extra)]})["scenarios"][0]
            self.assertEqual(case["rsi"]["reasons"], {why: 1})

    def test_unresolved_account_has_no_economic_difference_and_bad_votes_fail(self):
        data = fixture(count=270)
        data["bars"][508]["received_at"] = data["sessions"][255]["open"]
        view = market(data)
        row = dict(offer(view, 252), refit="abstained")
        for invalid in (row, dict(row, rsi=True), dict(row, rsi="unknown")):
            with self.assertRaises(ValueError):
                funded(view, {252: [invalid]})
        with self.assertRaises(ValueError):
            funded(view, {252: [dict(row, rsi="kept")]}, enabled=1)
        for case in funded(view, {252: [dict(row, rsi="kept")]})["scenarios"]:
            self.assertIsNone(case["rsi_vs_refit"])
            self.assertIsNone(case["rsi"]["ending_cash"])
            self.assertEqual(case["rsi_last_common_close"]["date"], data["sessions"][253]["date"])
            self.assertTrue(case["refit"]["complete"])
