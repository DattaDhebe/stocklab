"""Long-only chart references and conditional reservations on fictional sessions."""

import json
import unittest
from copy import deepcopy
from datetime import date

from stock_pick_lab.demo import _generate
from stock_pick_lab.economics import paper_plan
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.levels import _levels, research_levels
from stock_pick_lab.research import Market
from tests.test_economics import Tape
from tests.test_evidence import fixture


def market_for(data):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()


class LevelTests(unittest.TestCase):
    def assert_withheld(self, result):
        self.assertEqual(result["status"], "NO_TRADE")
        self.assertEqual(result["sizing_status"], "withheld")
        self.assertIsNone(result["scenarios"])
        self.assertTrue(result["reason"])
        for key in ("entry_reference", "entry_low", "entry_high", "stop_loss", "target",
                    "risk_per_share", "risk_per_share_local", "reward_risk", "quantity",
                    "reserved_capital", "planned_stop_loss"):
            self.assertIsNone(result[key], key)
        json.dumps(result, allow_nan=False)

    def test_custom_chart_target_leaves_the_original_policy_and_candidate_intact(self):
        market = Market(list(_generate("us")), date(2025, 12, 31), "INDEX:DEMO_US", selector="full")
        index = len(market.sessions) - 1
        row = market.analyze("XNAS:SPL_WAVE")
        before = deepcopy(row)
        plan = paper_plan(market, row["ticker"])
        for ratio in (.1, 2, 3.5, 10):
            result = research_levels(market, row, index, reward_risk=ratio)
            self.assertEqual(result, _levels(market, row, index, reward_risk=ratio))
            self.assertEqual(result["status"], "WATCH")
            self.assertEqual(result["sizing_status"], "conditional")
            self.assertIn("illustrative", result["title"].lower())
            self.assertIn("long", result["title"].lower())
            self.assertFalse(result["assumptions"]["target_used_for_exit"])
            self.assertIn("open", result["invalidation"].lower())
            self.assertEqual(result["entry_reference"], row["close"])
            self.assertEqual(result["stop_loss"], row["stop"])
            distance = row["close"] - row["stop"]
            self.assertAlmostEqual(result["risk_per_share"], distance)
            self.assertAlmostEqual(result["target"], row["close"] + ratio * distance)
            self.assertEqual(result["reward_risk"], ratio)
            self.assertEqual(result["quantity"], plan["quantity"])
            self.assertEqual(result["planned_stop_loss"], plan["planned_stop_loss"])
        self.assertIsNone(plan["target"])
        self.assertEqual(before, row)
        self.assertEqual(plan, paper_plan(market, row["ticker"]))

    def test_historical_levels_use_only_original_receipts_across_venues_and_costs(self):
        for venue in (("XNAS", "America/New_York", "USD", 1, 1),
                      ("XTKS", "Asia/Tokyo", "JPY", 1, 100),
                      ("XLON", "Europe/London", "GBP", .01, 10),
                      ("NSE", "Asia/Kolkata", "INR", 1, 1)):
            with self.subTest(exchange=venue[0]):
                data = fixture(*venue)
                if venue[0] == "NSE":
                    del data["cost_bps"]
                    data["charges"] = {"version": 1, "buy": [{"name": "fee", "fixed": 3,
                                                               "increment": 1}], "sell": []}
                else:
                    data.update(buy_tax_bps=3, sell_tax_bps=25)
                data["bars"].append(dict(data["bars"][398], volume=1, revision=1,
                                         received_at=data["sessions"][201]["decision"]))
                market = market_for(data)
                signal = market.at(199).market()
                row, = signal.candidates(199)
                result = research_levels(market, row, 199, capital=300000)
                self.assertEqual(result, research_levels(signal, row, 199, capital=300000))
                self.assertEqual(result["signal_date"], data["sessions"][199]["date"])
                plan = paper_plan(signal, row["ticker"], capital=300000)
                self.assertEqual(result["quantity"], plan["quantity"])
                self.assertGreater(result["quantity"], 0)
                self.assertEqual(result["quantity"] % venue[4], 0)
                self.assertEqual(result["reason"], plan["reason"])
                self.assertEqual(result["reserved_capital"], plan["reserved"])
                self.assertEqual(result["planned_stop_loss"], plan["planned_stop_loss"])
                self.assertEqual(result["entry_low"], plan["minimum_fill"])
                self.assertEqual(result["entry_high"], plan["maximum_fill"])
                self.assertAlmostEqual(result["risk_per_share_local"], result["risk_per_share"] * venue[3])
                self.assertEqual(result["assumptions"]["currency"], venue[2])
                if venue[0] != "NSE":
                    # Net at an unchanged raw price still includes slippage, venue duties and fees.
                    for name, factor in (("normal", 1), ("doubled", 2)):
                        branch = result["scenarios"][name]
                        value = row["close"] * branch["quantity"] * venue[3]
                        debit = value * (1 + .0005 * factor) * (1 + .00115 * factor)
                        proceeds = value * (1 - .0005 * factor) * (1 - .00335 * factor)
                        self.assertAlmostEqual(branch["flat"]["net_pnl"], proceeds - debit)
                json.dumps(result, allow_nan=False)

    def test_gross_price_scenarios_use_separate_lots_slippage_and_rounded_fees(self):
        tape = Tape()
        tape.lot_size = 5
        tape.cost_bps = 0
        tape.charges = {
            "version": 1,
            "buy": [{"name": "fee", "fixed": 100, "increment": 1}],
            "sell": [{"name": "service", "bps": 100, "maximum": 20, "increment": .05},
                     {"name": "tax", "bps": 1000, "on": ["service"], "increment": .01}],
        }
        result = research_levels(tape, tape.rows[0], 199, reward_risk=3)
        grid = result["scenarios"]
        self.assertEqual(grid["raw_open"], 100)
        self.assertEqual(grid["raw_sales"], {"bull": 112, "flat": 100, "bear": 96, "adverse_gap": 91.2})
        self.assertGreater(grid["above_band_open"], result["entry_high"])
        self.assertIn("intraday", grid["assumptions"].lower())
        for name, multiple, qty in (("normal", 1, 80), ("doubled", 2, 55)):
            branch = grid[name]
            self.assertEqual(branch["quantity"], qty)
            cost = 100 * (1 + .0005 * multiple) * qty + 100 * multiple
            self.assertAlmostEqual(branch["outlay"], cost)
            for case, price in grid["raw_sales"].items():
                outcome = branch[case]
                proceeds = price * (1 - .0005 * multiple) * qty - 22 * multiple
                self.assertEqual(outcome["status"], "illustration")
                self.assertAlmostEqual(outcome["net_pnl"], proceeds - cost)
                self.assertAlmostEqual(outcome["net_pct"], 100 * (proceeds / cost - 1))
            self.assertEqual(branch["above_band"]["reason"], "open_gap")
            self.assertEqual(branch["above_band"]["quantity"], 0)
            self.assertEqual(branch["illiquid_exit"]["status"], "unresolved")
            for key in ("above_band", "illiquid_exit"):
                self.assertIsNone(branch[key]["net_pnl"])
                self.assertIsNone(branch[key]["net_pct"])

    def test_scenarios_withhold_returns_when_the_entry_is_not_supported(self):
        tape = Tape()
        tape.cost_bps = 100
        tape.lot_size = 80
        scenarios = research_levels(tape, tape.rows[0], 199)["scenarios"]
        self.assertEqual(scenarios["normal"]["quantity"], 80)
        self.assertEqual(scenarios["doubled"]["quantity"], 0)
        self.assertEqual(scenarios["doubled"]["bull"]["reason"], "size_below_lot")
        self.assertIsNone(scenarios["doubled"]["bull"]["net_pnl"])
        tape.lot_size = 1
        tape.rows[0]["stop"] = 90
        branch = research_levels(tape, tape.rows[0], 199)["scenarios"]["normal"]
        self.assertGreater(branch["reserved_quantity"], 0)
        self.assertEqual(branch["quantity"], 0)
        self.assertEqual(branch["flat"]["reason"], "entry_risk")
        self.assertIsNone(branch["illiquid_exit"]["net_pnl"])

    def test_custom_cost_stress_distinguishes_original_quantity_from_refused_lot(self):
        tape = Tape()
        tape.cost_bps = 100
        tape.lot_size = 80
        data = research_levels(tape, tape.rows[0], 199, gross_move_pct=1.5)["scenarios"]["custom"]
        self.assertEqual(data["raw_sale"], 101.5)
        self.assertEqual(data["normal"]["quantity"], 80)
        self.assertGreater(data["normal"]["net_pnl"], 0)
        self.assertEqual(data["doubled_same_quantity"]["quantity"], 80)
        self.assertLess(data["doubled_same_quantity"]["net_pnl"], 0)
        self.assertFalse(data["positive_under_both_at_original_size"])
        self.assertTrue(data["normal"]["positive_after_costs"])
        self.assertIsNone(data["doubled_resized"]["positive_after_costs"])
        self.assertEqual(data["doubled_resized"]["reason"], "size_below_lot")
        self.assertIsNone(data["doubled_resized"]["net_pnl"])
        for invalid in (True, -100, float("nan"), 1001):
            self.assert_withheld(research_levels(tape, tape.rows[0], 199, gross_move_pct=invalid))

    def test_unknown_costs_leave_only_price_references_and_sizing_needs_one_lot(self):
        data = fixture()
        del data["cost_bps"]
        market = market_for(data)
        row, = market.candidates(199)
        result = research_levels(market, row, 199)
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["reason"], "costs_unknown")
        self.assertEqual(result["sizing_status"], "withheld")
        self.assertGreater(result["target"], result["entry_high"])
        self.assertIsNone(result["scenarios"]["normal"]["quantity"])
        self.assertIsNone(result["scenarios"]["normal"]["bull"]["net_pnl"])
        for key in ("quantity", "reserved_capital", "planned_stop_loss"):
            self.assertIsNone(result[key])
        funded = research_levels(market, row, 199, cost_bps=0)
        self.assertGreater(funded["quantity"], 0)
        small = research_levels(market, row, 199, cost_bps=0, capital=1)
        self.assertEqual(small["reason"], "size_below_lot")
        self.assertEqual(small["quantity"], 0)
        self.assertEqual(small["sizing_status"], "withheld")
        self.assertIsNone(small["reserved_capital"])

    def test_no_numeric_levels_for_rejections_stale_or_mismatched_candidates(self):
        market = market_for(fixture())
        row, = market.candidates(199)
        rejected, = market.candidates(198)
        self.assert_withheld(research_levels(market, rejected, 198))
        self.assert_withheld(research_levels(market, dict(rejected, status="WATCH", stop=100), 198))
        for index in (True, -1, 999, 200):
            self.assert_withheld(research_levels(market, row, index))
        for invalid in (None, {}, dict(row, ticker="XNAS:OTHER"), dict(row, issuer="OTHER"),
                        dict(row, status="NO_TRADE"), dict(row, volume=10), dict(row, lot_size=5),
                        dict(row, stop=row["stop"] + .1), dict(row, close=float("inf"))):
            self.assert_withheld(research_levels(market, invalid, 199))
        for invalid in (dict(row, stop=None), dict(row, stop=row["close"]), dict(row, stop=1),
                        dict(row, close=float("nan")), dict(row, stop=False), dict(row, volume=-1)):
            self.assert_withheld(_levels(market, invalid, 199))

    def test_invalid_settings_never_suggest_a_position(self):
        market = market_for(fixture())
        row, = market.candidates(199)
        for ratio in (True, .09, 10.1, "2", float("inf"), float("nan"), None):
            self.assert_withheld(research_levels(market, row, 199, reward_risk=ratio))
        for kwargs in ({"capital": -1}, {"cost_bps": float("nan")}, {"cost_bps": True}):
            self.assert_withheld(research_levels(market, row, 199, **kwargs))
