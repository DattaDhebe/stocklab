"""Check disjoint exclusions and matched samples for historical momentum corrections."""

import json
import unittest
from datetime import date
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.peer_learning import Decision, PeerWalk
from stock_pick_lab.peer_metrics import PeerComparison
from tests.test_peer_learning import FORECAST, features


def prediction(rise, profit, keep):
    return {"gross": Decimal(".01"), "sale_rise": Decimal(rise), "profit": Decimal(profit),
            "judgment": "kept" if keep else "below_prior"}


def adjusted(year=2025):
    models = {"original": prediction(".6", ".3", False), "market": prediction(".8", ".7", True),
              "peers": prediction(".4", ".2", False)}
    state = {"status": "adjusted"}
    return Decision(date(year, 1, 1), 1, 1, state, state.copy(), models)


def sale(gross=.02, net=.01, cash=10):
    return {"status": "completed", "reason": "time", "sale_rise": gross > 0, "win": net > 0, "gross_return": gross,
            "net_return": net, "net_pnl": cash}


def observation(normal=None, doubled=None, *, complete=True):
    return {"coverage": {"complete": complete}, "normal": normal or sale(), "doubled": doubled or sale()}


class PeerMetricTests(unittest.TestCase):
    def test_the_two_cost_cases_must_describe_the_original_offer(self):
        audit, decision = PeerComparison(), adjusted()
        first = dict(sale(), ticker="XNAS:AAA", issuer="ALPHA", rank=1)
        before = audit.report()
        for pair in (
            observation(first, dict(first, issuer="BETA")),
            observation(first, dict(first, rank=2)),
            observation(first, {"status": "unfilled", "ticker": "XNAS:BBB", "issuer": "ALPHA"}),
            observation(dict(first, day=str(decision.day))),
            observation(dict(first, signal_date="2022-01-01")),
            dict(observation(), coverage={"complete": True, "reason": "missing_session"}),
        ):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                audit.add(decision, pair)
            self.assertEqual(audit.report(), before)
        audit.add(decision, observation(first, {"status": "unfilled"}))
        self.assertEqual(audit.report()["normal"]["completed"], 1)

    def test_all_pairs_match_within_each_cost_and_signal_year(self):
        audit = PeerComparison()
        audit.add(adjusted(), observation(doubled=sale(.005, -.01, -10)))
        second = adjusted(2026)
        second.models["original"] = prediction(".5", ".5", True)
        second.models["market"] = prediction(".3", ".2", False)
        second.models["peers"] = prediction(".7", ".5", True)
        audit.add(second, observation(sale(-.02, .01, 8), {"status": "unfilled"}))
        summary = audit.report()
        result = summary["normal"]
        self.assertEqual(result["completed"], 2)
        for model in result["models"].values():
            self.assertEqual(model["sale_rise"]["scored"], 2)
            self.assertEqual(model["profit"]["scored"], 2)
        original = result["models"]["original"]
        self.assertEqual(original["profit"]["positive_calls"], 1)
        self.assertEqual(original["profit"]["precision"], 1)
        self.assertEqual(original["sale_rise"]["precision"], .5)
        self.assertEqual(original["profit"]["brier"], .37)
        self.assertEqual(original["sale_rise"]["brier"], .205)
        self.assertEqual(result["market_minus_original"]["sale_rise_brier_change"], -.14)
        self.assertEqual(result["market_minus_original"]["profit_brier_change"], -.005)
        self.assertEqual(result["peers_minus_original"]["profit_brier_change"], .075)
        self.assertEqual(result["peers_minus_market"]["profit_brier_change"], .08)
        self.assertEqual(result["peers_minus_market"]["added"]["mean_net_pnl"], 8)
        self.assertEqual(result["peers_minus_market"]["removed"]["mean_net_pnl"], 10)
        self.assertEqual(result["peers_minus_original"]["shared"], 1)
        self.assertEqual(result["peers_minus_original"]["none"], 1)
        self.assertEqual(summary["doubled"]["completed"], 1)
        self.assertEqual(summary["doubled"]["unfilled"], 1)
        self.assertEqual(summary["doubled"]["models"]["market"]["kept"]["mean_net_pnl"], -10)
        self.assertEqual(summary["doubled"]["models"]["market"]["profit"]["precision"], 0)
        self.assertEqual(set(summary["by_signal_year"]), {"2025", "2026"})
        self.assertEqual(summary["by_signal_year"]["2026"]["doubled"]["completed"], 0)
        self.assertEqual(summary["by_signal_year"]["2025"]["normal"]["completed"], 1)
        json.dumps(summary, allow_nan=False)

    def test_fallback_and_warmup_have_separate_matched_samples(self):
        walk, audit = PeerWalk(), PeerComparison()
        walk.begin(date(2023, 12, 31))
        audit.add(walk.project(FORECAST, features(None, None)), observation())
        walk.begin(date(2024, 1, 2))
        audit.add(walk.project(FORECAST, features()), observation())
        market_only = adjusted()
        market_only.peers.update(status="missing_peer")
        market_only.models["peers"] = market_only.models["market"]
        # A missing peer forecast inherits the market correction.
        audit.add(Decision(market_only.day, 1, None, {"status": "adjusted"}, market_only.peers,
                           market_only.models), observation())
        audit.add(adjusted(), observation())
        report = audit.report()
        self.assertEqual(report["warmup"], 1)
        self.assertEqual((report["missing_market"], report["missing_peer"]), (1, 1))
        result = report["normal"]
        self.assertEqual(result["completed"], 4)
        self.assertEqual(result["after_warmup"]["completed"], 3)
        self.assertEqual(result["after_warmup"]["peers_minus_market"]["paired"], 3)
        subsets = result["adjusted_only"]
        self.assertEqual(subsets["market"]["completed"], 2)
        self.assertEqual(subsets["peers"]["completed"], 1)
        self.assertEqual(result["peers_minus_market"]["profit_brier_change"], .1375)
        self.assertEqual(subsets["peers"]["peers_minus_market"]["profit_brier_change"], .55)
        self.assertEqual(subsets["peers"]["peers_minus_original"]["profit_brier_change"], .15)
        self.assertEqual(subsets["market"]["market_minus_original"]["profit_brier_change"], -.4)

    def test_incomplete_coverage_and_abstentions_never_grade_any_cost(self):
        walk, audit = PeerWalk(), PeerComparison()
        walk.begin(date(2024, 12, 31))
        audit.add(walk.project({"judgment": "abstained"}, features()), observation())
        audit.add(adjusted(), observation(complete=False))
        audit.add(adjusted(), observation({"status": "unresolved"}, {"status": "skipped"}))
        report = audit.report()
        self.assertEqual((report["mature"], report["abstained"], report["excluded_coverage"]), (3, 1, 1))
        self.assertEqual(report["normal"]["unresolved"], 1)
        self.assertEqual(report["doubled"]["skipped"], 1)
        for cost in ("normal", "doubled"):
            self.assertEqual(report[cost]["completed"], 0)
            self.assertIsNone(report[cost]["models"]["market"]["profit"]["brier"])
            self.assertIsNone(report[cost]["models"]["peers"]["kept"]["net_win_rate_pct"])
            self.assertIsNone(report[cost]["market_minus_original"]["sale_rise_brier_change"])
        self.assertIsNone(PeerComparison().report()["normal"]["models"]["original"]["profit"]["precision"])
        json.dumps(report, allow_nan=False)

    def test_raw_dispositions_still_reconcile_when_exclusions_overlap(self):
        walk, audit = PeerWalk(), PeerComparison()
        walk.begin(date(2024, 12, 31))
        abstention = walk.project({"judgment": "abstained"}, features())
        audit.add(abstention, observation({"status": "unresolved"}, complete=False))
        audit.add(adjusted(), observation({"status": "skipped"}, {"status": "unfilled"}))
        result = audit.report()
        self.assertEqual((result["abstained"], result["excluded_coverage"]), (0, 1))
        self.assertEqual(result["normal"]["raw_statuses"]["unresolved"], 1)
        self.assertEqual(result["doubled"]["raw_statuses"]["completed"], 1)
        self.assertEqual(result["normal"]["unresolved"], 0)
        for key in ("normal", "doubled"):
            count = sum(result[key][status] for status in result[key]["raw_statuses"])
            self.assertEqual(count + result["excluded_coverage"] + result["abstained"], result["mature"])

    def test_reject_a_changed_model_claiming_to_be_a_fallback(self):
        audit = PeerComparison()
        decision = adjusted()
        decision.peers["status"] = "insufficient_history"
        with self.assertRaises(ValueError):
            audit.add(decision, observation())
        self.assertEqual(audit.report()["mature"], 0)

    def test_precision_before_rounding_and_immutable_report(self):
        d, audit = adjusted(), PeerComparison()
        d.models["market"] = prediction(".5", ".5", True)
        d.models["peers"] = prediction(".5", ".49999999999999999999", True)
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            audit.add(d, observation())
            report = audit.report()
        self.assertEqual(report["normal"]["models"]["peers"]["profit"]["positive_calls"], 0)
        self.assertEqual(report["normal"]["peers_minus_market"]["profit_brier_change"], 1e-20)
        d.models["market"]["profit"] = Decimal(1)
        report["normal"]["completed"] = 999
        self.assertEqual(audit.report()["normal"]["completed"], 1)
        self.assertEqual(audit.report()["normal"]["models"]["market"]["profit"]["brier"], .25)

    def test_invalid_either_cost_or_unequal_gross_rejected_before_update(self):
        audit = PeerComparison()
        audit.add(adjusted(), observation())
        before = audit.report()
        for invalid in (observation(doubled=dict(sale(), win=1)), observation({"status": "other"}),
                        observation(complete=1), observation({"status": "unfilled", "win": True})):
            with self.assertRaises(ValueError):
                audit.add(adjusted(), invalid)
        d = adjusted()
        d.models["peers"]["gross"] = Decimal(1)
        with self.assertRaises(ValueError):
            audit.add(d, observation())
        self.assertEqual(audit.report(), before)
