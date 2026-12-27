"""Frozen research selections on deliberately fictional exchange sessions."""

import json
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.shortlist import audit_shortlists, freeze_shortlists
from tests.test_evidence import fixture


class ShortlistTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "prices.json"
        self.data = fixture(count=217)
        self.days = [date.fromisoformat(s["date"]) for s in self.data["sessions"]]
        self.ticker = self.data["listings"][0]["ticker"]

    def market(self, day=204, cutoff=None):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return load_evidence(self.path, self.days[day], cutoff).market()

    def reserve(self, market, i=199, probability=.75):
        watch = [r for r in market.candidates(i) if r["status"] == "WATCH"]
        scores = {r["ticker"]: probability for r in watch}
        return {"probabilities": scores, "shortlists": freeze_shortlists(watch, scores)}

    def audit(self, market, probability=.75):
        return audit_shortlists(market, {self.days[199]: self.reserve(market, probability=probability)},
                                prior=.25)["disjoint"]

    def test_order_ties_abstentions_and_optional_momentum(self):
        scores = {"XNYS:" + k: p for k, p in zip("EDCBA", (None, .49, .5, .5, .5), strict=True)}
        watch = [{"ticker": k, "status": "WATCH", "close": 20 + i,
                  "features": {"sma_200": 10, "volatility_adjusted_momentum": i if i < 4 else None}}
                 for i, k in enumerate(scores)]
        frozen = freeze_shortlists(watch, scores)
        self.assertEqual(frozen["calls"], ["XNYS:A", "XNYS:B", "XNYS:C"])
        self.assertEqual(frozen["trend"], frozen["calls"])
        self.assertEqual(frozen["momentum"], ["XNYS:B", "XNYS:C", "XNYS:D"])
        self.assertEqual(frozen, freeze_shortlists(watch[::-1], scores))
        scores["XNYS:B"] = .1
        self.assertEqual(freeze_shortlists(watch, scores)["rank"], ["XNYS:A", "XNYS:C", "XNYS:D"])
        self.assertEqual(freeze_shortlists(watch, scores)["calls"], ["XNYS:A", "XNYS:C"])
        with self.assertRaises(ValueError):
            freeze_shortlists(watch + watch[:1], scores)

    def test_correct_direction_and_wrong_trade_after_stop(self):
        self.data["bars"][400]["low"] = 116
        result = self.audit(self.market())
        for scenario in ("normal", "doubled"):
            price = result["direction"][scenario]["calls"]
            self.assertEqual((price["known"], price["correct"], price["rises"]), (1, 1, 1))
            self.assertEqual(price["brier"], .0625)
            self.assertEqual(price["prior"]["brier"], .5625)
            self.assertEqual(price["non_rise"]["brier"], 1)
            ledger = result["economics"][scenario]["calls"]
            self.assertEqual((ledger["completed"], ledger["wins"], ledger["losses"]), (1, 0, 1))
            self.assertLess(ledger["net"], 0)
            self.assertEqual(ledger["profit_factor"], 0)
            self.assertEqual(result["economics"][scenario]["calls_minus_per_session"]["cash"], ledger["net"])
            self.assertEqual(result["execution_counts"][scenario]["calls"]["idle"], 2)
        self.assertLess(result["economics"]["doubled"]["calls"]["net"],
                        result["economics"]["normal"]["calls"]["net"])

    def test_all_scores_include_unselected_unknown_without_blocking_selected_fills(self):
        original = self.data["listings"][0]
        prices = [b for b in self.data["bars"] if b["ticker"] == self.ticker]
        for name, terminal in zip(("B", "C", "D", "E"), (119.9, 120.4, 119.8, None), strict=True):
            ticker = "XNAS:" + name
            self.data["listings"].append(dict(original, issuer=name, ticker=ticker))
            rows = [dict(b, issuer=name, ticker=ticker) for b in prices]
            if terminal is None:
                del rows[204]
            else:
                rows[204].update(close=terminal, low=119.7)
            self.data["bars"].extend(rows)
        market = self.market()
        watch = market.candidates(199)
        names = sorted(row["ticker"] for row in watch)
        scores = dict(zip(names, (.8, .75, .45, .2, .1), strict=True))
        frozen = {"probabilities": scores, "shortlists": freeze_shortlists(watch, scores)}
        report = audit_shortlists(market, {self.days[199]: frozen})["disjoint"]
        result = report["direction"]["normal"]["scored"]
        self.assertEqual((result["true_positive"], result["false_positive"],
                          result["true_negative"], result["false_negative"]), (1, 1, 1, 1))
        self.assertEqual((result["accuracy"], result["precision"], result["recall"]), (.5, .5, .5))
        self.assertEqual((result["scored"], result["unknown"], result["known"]), (5, 1, 4))
        self.assertEqual(result["accuracy_bounds"], [.4, .6])
        self.assertIsNone(result["prior"])
        self.assertEqual(report["economics"]["normal"]["calls"]["completed"], 2)
        self.assertEqual(report["economics"]["normal"]["rank"]["completed"], 3)
        scores["XNAS:E"] = .99
        with self.assertRaises(ValueError):
            audit_shortlists(market, {self.days[199]: frozen})
        frozen["shortlists"] = freeze_shortlists(watch, scores)
        report = audit_shortlists(market, {self.days[199]: frozen})["disjoint"]
        self.assertIsNone(report["economics"])
        self.assertEqual(report["execution_counts"]["normal"]["rank"]["completed"], 2)

    def test_break_even_net_is_not_a_win_and_opening_gates_are_independent(self):
        self.data["cost_bps"] = 0
        self.data["bars"][400].update(open=119.94)
        self.data["bars"][408].update(close=120.06, low=119.95)
        result = self.audit(self.market())
        normal = result["economics"]["normal"]["calls"]
        self.assertEqual((normal["wins"], normal["breakeven"], normal["losses"]), (0, 1, 0))
        self.assertEqual(result["economics"]["doubled"]["calls"]["losses"], 1)
        self.data["bars"][400].update(open=120.45, high=120.5)
        result = self.audit(self.market())
        self.assertEqual(result["economics"]["normal"]["calls"]["completed"], 1)
        self.assertEqual(result["economics"]["doubled"]["calls"]["unfilled"], 1)
        self.assertEqual(result["direction"]["normal"]["calls"]["known"], 1)
        self.assertEqual(result["direction"]["doubled"]["calls"]["unfilled"], 1)

    def test_fifth_close_flat_and_action_after_exit(self):
        self.data["bars"][400]["low"] = 115
        self.data["bars"][408].update(close=120.06, low=119.95)
        scored = self.audit(self.market())["direction"]["normal"]["scored"]
        self.assertEqual((scored["flat"], scored["correct"]), (1, 0))
        self.assertEqual(scored["non_rise"]["accuracy"], 1)
        self.data["actions"] = [{
            "ticker": self.ticker, "issuer": "CITY", "kind": "dividend", "amount": .1,
            "known_at": self.data["sessions"][203]["close"], "ex_date": self.days[204].isoformat(),
        }]
        result = self.audit(self.market())
        self.assertEqual(result["economics"]["normal"]["calls"]["losses"], 1)
        self.assertEqual(result["direction"]["normal"]["calls"]["unknown"], 1)

    def test_empty_abstain_and_negative_forecasts_are_distinct(self):
        market = self.market()
        empty = audit_shortlists(market, {})
        self.assertIsNone(empty["reservation_coverage"]["complete"])
        self.assertIsNone(empty["disjoint"]["economics"])
        for probability in (None, .1):
            result = self.audit(market, probability)
            self.assertEqual(result["offers"]["calls"]["mature"], 0)
            self.assertEqual(result["coverage"]["abstentions"], int(probability is None))
            self.assertEqual(result["coverage"]["negative_predictions"], int(probability is not None))
            self.assertEqual(result["offers"]["rank"]["mature"], int(probability is not None))
            cash = result["economics"]["normal"]["calls"]
            self.assertEqual(cash["net"], 0)
            self.assertIsNone(cash["hit_rate"])
            self.assertIsNone(cash["profit_factor"])
            self.assertIsNone(cash["expectancy"])
            advantage = result["economics"]["normal"]["calls_minus_per_session"]["rank"]
            if probability is not None:
                # Entry and exit assumptions use the actual affordable quantity, no idle-slot dilution.
                buy = Decimal(120) * Decimal("1.0005") * Decimal("1.00085")
                sell = Decimal("120.4") * Decimal("0.9995") * Decimal("0.99915")
                self.assertEqual(advantage, float((buy - sell) * 83))
            self.assertIsNone(result["direction"]["normal"]["calls"]["accuracy"])

    def test_missed_original_occupies_full_window_even_after_early_exit(self):
        market = self.market(210)
        schedule = {self.days[i]: self.reserve(market, i) for i in (205, 204, 203, 200)}
        schedule[self.days[199]] = None
        report = audit_shortlists(market, schedule)
        self.assertFalse(report["verified_accuracy"])
        self.assertFalse(report["verified_forward"])
        self.assertEqual(report["reservation_coverage"]["session_fraction"], .8)
        self.assertEqual(report["all"]["coverage"]["sessions"], 5)
        primary = report["disjoint"]
        self.assertEqual(primary["coverage"]["sessions"], 2)
        self.assertEqual(primary["coverage"]["missed_mature_sessions"], 1)
        self.assertEqual(primary["coverage"]["missed_rows"], 1)
        self.assertEqual(primary["offers"]["calls"]["mature"], 1)
        self.assertIn("missed_mature_session", primary["economics_blocked_by"])
        self.assertIsNone(primary["economics"])
        schedule[self.days[199]] = self.reserve(market)
        schedule[self.days[200]] = None
        report = audit_shortlists(market, schedule)
        self.assertIsNone(report["all"]["economics"])
        self.assertIsNotNone(report["disjoint"]["economics"])
        self.assertEqual(report["disjoint"]["offers"]["calls"]["mature"], 2)

    def test_pending_before_decision_clocks_and_no_mature_cash(self):
        early = datetime.fromisoformat(self.data["sessions"][204]["close"])
        market = self.market(204, early)
        pending = self.audit(market)
        self.assertEqual(pending["coverage"]["pending_sessions"], 1)
        self.assertEqual(pending["offers"]["calls"]["pending"], 1)
        self.assertEqual(pending["direction"]["normal"]["scored"]["known"], 0)
        self.assertIsNone(pending["economics"])
        agenda = {self.days[199]: None}
        blocks = audit_shortlists(market, agenda)["all"]["economics_blocked_by"]
        self.assertNotIn("missed_mature_session", blocks)
        self.assertIn("missed_mature_session",
                      audit_shortlists(self.market(), agenda)["all"]["economics_blocked_by"])

    def test_verified_unfilled_and_missing_path_after_stop(self):
        self.data["bars"][400].update(open=124, high=125)
        missed = self.audit(self.market())
        self.assertEqual(missed["direction"]["normal"]["scored"]["unfilled"], 1)
        self.assertEqual(missed["economics"]["normal"]["rank"]["unfilled"], 1)
        del self.data["bars"][408]
        unknown = self.audit(self.market())
        self.assertEqual(unknown["direction"]["normal"]["scored"]["unknown"], 1)
        self.assertEqual(unknown["economics"]["normal"]["rank"]["net"], 0)
        self.data["bars"][400].update(open=120, high=121, low=115)
        stopped = self.audit(self.market())
        self.assertEqual(stopped["direction"]["normal"]["scored"]["unknown"], 1)
        self.assertEqual(stopped["economics"]["normal"]["rank"]["losses"], 1)

    def test_missing_issuer_price_and_missing_costs_withhold_economics(self):
        del self.data["cost_bps"]
        no_costs = self.audit(self.market())
        self.assertIsNone(no_costs["economics"])
        self.assertEqual(no_costs["direction"]["normal"]["scored"]["known"], 1)
        self.data["cost_bps"] = 17
        del self.data["bars"][408]
        incomplete = self.audit(self.market(), .1)
        self.assertIsNone(incomplete["economics"])
        self.assertEqual(incomplete["execution_counts"]["normal"]["rank"]["unresolved"], 1)
        self.assertEqual(incomplete["direction"]["normal"]["scored"]["accuracy_bounds"], [0, 1])
        self.assertIsNone(incomplete["direction"]["normal"]["scored"]["brier"])

    def test_invalid_reservations_rejected_even_when_pending(self):
        market = self.market(200)
        for invalid in (True, 2, -.01, "0.5", float("nan"), float("inf"), {}, []):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.reserve(market, probability=invalid)
        for invalid in ({}, {"probabilities": {}, "shortlists": {}},
                        {**self.reserve(market), "shortlists": {}}, {**self.reserve(market), "outcome": .8}):
            with self.assertRaises(ValueError):
                audit_shortlists(market, {self.days[199]: invalid})
        with self.assertRaises(ValueError):
            audit_shortlists(market, {self.days[201]: None})
        with self.assertRaises(ValueError):
            audit_shortlists(market, {}, prior=True)

    def test_rebuild_from_manifest_leaves_market_and_frozen_inputs_untouched(self):
        market = self.market()
        record = self.reserve(market)
        original = json.dumps(record, sort_keys=True)
        market.series[self.ticker].clear()
        prior_view = market._previous
        result = audit_shortlists(market, {self.days[199]: record})
        self.assertEqual(result["disjoint"]["economics"]["normal"]["calls"]["wins"], 1)
        self.assertEqual(json.dumps(record, sort_keys=True), original)
        self.assertIs(market._previous, prior_view)
        self.assertEqual(market.series[self.ticker], {})
        json.dumps(result, allow_nan=False)
