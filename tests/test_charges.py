"""Synthetic schedules with hand-calculated currency amounts."""

import json
import unittest
from datetime import date, timedelta

from stock_pick_lab.charges import estimate_charges, validate_charges
from stock_pick_lab.economics import paper_plan
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_economics import Tape
from tests.test_evidence import fixture


def profile(*lines):
    return {"version": 1, "buy": list(lines), "sell": []}


class SensitivityTests(unittest.TestCase):
    def test_assumed_price_and_side_costs_in_local_units_do_not_change_the_plan(self):
        for venue in (("XNAS", "America/New_York", "USD", 1, 1),
                      ("XTKS", "Asia/Tokyo", "JPY", 1, 100),
                      ("XLON", "Europe/London", "GBP", .01, 10),
                      ("NSE", "Asia/Kolkata", "INR", 1, 1)):
            with self.subTest(exchange=venue[0]):
                data = fixture(*venue)
                data.update(buy_tax_bps=3, sell_tax_bps=7)
                day = date.fromisoformat(data["sessions"][-1]["date"])
                market = Evidence(_Manifest(data), day, None).market()
                ticker = data["listings"][0]["ticker"]
                original = paper_plan(market, ticker, capital=300000)
                plan = paper_plan(market, ticker, capital=300000, gross_move_pct=.5)
                study = plan.pop("cost_sensitivity")
                self.assertEqual(original, plan)
                self.assertEqual(study["normal"]["quantity"], original["quantity"])
                opening = original["close"] * .995
                self.assertAlmostEqual(study["raw_open"], opening)
                self.assertAlmostEqual(study["raw_sale"], opening * 1.005)
                for name, factor in (("normal", 1), ("doubled", 2)):
                    case = study[name]
                    self.assertEqual(case["status"], "illustration")
                    qty = case["quantity"]
                    self.assertGreater(qty, 0)
                    self.assertEqual(qty % venue[4], 0)
                    buy = opening * (1 + .0005 * factor) * qty * venue[3]
                    sell = opening * 1.005 * (1 - .0005 * factor) * qty * venue[3]
                    cost = buy * (1 + .00115 * factor)
                    proceeds = sell * (1 - .00155 * factor)
                    self.assertAlmostEqual(case["outlay"], cost)
                    self.assertAlmostEqual(case["proceeds"], proceeds)
                    self.assertAlmostEqual(case["net_pnl"], proceeds - cost)
                    self.assertAlmostEqual(case["net_pct"], 100 * (proceeds / cost - 1))
                    self.assertEqual(case["covers_costs"], proceeds >= cost)
                json.dumps(study, allow_nan=False)

    def test_exact_break_even_after_slippage_and_rounded_fee_is_not_positive(self):
        tape = Tape()
        tape.cost_bps = 0
        tape.rows[0]["volume"] = 100
        # One unit bought at 99.54975 and sold at 100.4447525 before the fee.
        tape.charges = profile({"name": "service", "fixed": .8950025, "increment": .0000001})
        for move, sign in [(0, -1), (.99999999999, -1), (1, 0), (1.00000000001, 1)]:
            with self.subTest(move=move):
                study = paper_plan(tape, "XNAS:A", gross_move_pct=move)["cost_sensitivity"]
                case = study["normal"]
                self.assertEqual(case["quantity"], 1)
                self.assertEqual(case["buy_charges"]["total"], .8950025)
                self.assertEqual(study["doubled"]["buy_charges"]["total"], 1.790005)
                self.assertEqual(case["covers_costs"], sign >= 0)
                self.assertEqual(case["positive_after_costs"], sign > 0)
                self.assertFalse(study["positive_under_both_at_original_size"])
                for field in ("net_pnl", "net_pct"):
                    self.assertEqual((case[field] > 0) - (case[field] < 0), sign)
                self.assertFalse(study["doubled"]["covers_costs"])

    def test_admission_is_separate_for_each_cost_scenario(self):
        tape = Tape()
        tape.cost_bps = 100
        tape.lot_size = 80
        study = paper_plan(tape, "XNAS:A", gross_move_pct=5)["cost_sensitivity"]
        self.assertEqual(study["normal"]["quantity"], 80)
        self.assertEqual(study["doubled"]["reason"], "size_below_lot")
        self.assertEqual(study["doubled"]["quantity"], 0)
        self.assertIsNone(study["doubled"]["covers_costs"])
        self.assertIsNone(study["doubled"]["positive_after_costs"])
        self.assertEqual(study["doubled_same_quantity"]["quantity"], 80)
        self.assertTrue(study["positive_under_both_at_original_size"])
        tape.rows[0]["stop"] = 99.5
        plan = paper_plan(tape, "XNAS:A", gross_move_pct=5)
        self.assertEqual(plan["status"], "WATCH")
        case = plan["cost_sensitivity"]["normal"]
        self.assertEqual((case["reason"], case["reserved_quantity"], case["quantity"]),
                         ("entry_risk", 80, 0))
        self.assertIsNone(case["net_pnl"])

    def test_each_reservation_includes_rounded_sell_fees_and_their_tax(self):
        tape = Tape()
        tape.cost_bps = 0
        tape.lot_size = 5
        tape.charges = profile({"name": "purchase", "fixed": 100, "increment": 1})
        tape.charges["sell"] = [
            {"name": "service", "bps": 100, "minimum": 10, "maximum": 20, "increment": 1},
            {"name": "tax", "bps": 1000, "on": ["service"], "increment": .01},
        ]
        report = paper_plan(tape, "XNAS:A", gross_move_pct=1)["cost_sensitivity"]
        for name, qty, factor in (("normal", 80, 1), ("doubled", 55, 2)):
            # Fees consume 122 or 244 of the 500 available stop budget.
            case = report[name]
            self.assertEqual(case["reserved_quantity"], qty)
            self.assertEqual(case["sell_charges"]["lines"], {"service": 20 * factor, "tax": 2 * factor})
            entry = 99.5 * (1 + .0005 * factor)
            exit_price = 100.495 * (1 - .0005 * factor)
            self.assertAlmostEqual(case["net_pnl"], qty * (exit_price - entry) - 122 * factor)

    def test_unknown_costs_and_refused_positions_cannot_imply_coverage(self):
        for reason in ("cutoff_missing", "screen_rejected", "costs_unknown", "charges_exceed_proceeds"):
            tape = Tape()
            if reason == "cutoff_missing":
                tape.as_of += timedelta(days=1)
            elif reason == "screen_rejected":
                tape.rows[0].update(status="NO_TRADE", reasons=["history_gap"], close=None, stop=None)
            elif reason == "costs_unknown":
                tape.cost_bps = None
            else:
                tape.cost_bps = 0
                tape.charges = dict(profile(), sell=[{"name": "sale", "fixed": 20, "increment": 1}])
            with self.subTest(reason=reason):
                report = paper_plan(tape, "XNAS:A", gross_move_pct=-99.99)["cost_sensitivity"]
                self.assertIsNone(report["positive_under_both_at_original_size"])
                for name in ("normal", "doubled", "doubled_same_quantity"):
                    case = report[name]
                    self.assertEqual(case["reason"], reason)
                    for field in ("net_pnl", "net_pct", "covers_costs", "positive_after_costs"):
                        self.assertIsNone(case[field])

    def test_cost_comparison_reprices_the_original_lot_before_resizing(self):
        tape = Tape()
        tape.cost_bps = 0
        tape.lot_size = 5
        tape.charges = profile({"name": "fixed", "fixed": 100, "increment": 1})
        result = paper_plan(tape, "XNAS:A", gross_move_pct=2.5)["cost_sensitivity"]
        self.assertTrue(result["normal"]["positive_after_costs"])
        self.assertFalse(result["positive_under_both_at_original_size"])
        held = result["doubled_same_quantity"]
        self.assertFalse(held["positive_after_costs"])
        self.assertEqual(held["quantity"], result["normal"]["quantity"])
        self.assertLess(result["doubled"]["quantity"], held["quantity"])
        self.assertEqual(held["buy_charges"]["total"], 200)
        self.assertAlmostEqual(held["net_pnl"], held["quantity"] * (99.5 * 1.025 * .999 - 99.5 * 1.001) - 200)

    def test_input_bounds_and_stable_cost_assumptions(self):
        for move in (True, -100, -101, 1001, float("inf"), float("nan"), "1"):
            with self.subTest(move=move), self.assertRaisesRegex(ValueError, "gross_move_pct"):
                paper_plan(Tape(), "XNAS:A", gross_move_pct=move)

        class Changed(Tape):
            def context(self):
                self.sell_tax_bps = 25
                return super().context()

        with self.assertRaisesRegex(ValueError, "changed"):
            paper_plan(Changed(), "XNAS:A", gross_move_pct=0)


class ChargeTests(unittest.TestCase):
    def test_half_up_uses_currency_steps_then_tax_on_the_rounded_lines(self):
        rules = profile(
            {"name": "service", "bps": 10, "fixed": .025, "increment": .05},
            {"name": "venue", "fixed": .5, "increment": 1},
            {"name": "tax", "bps": 1000, "on": ["service", "venue"], "increment": .01},
        )
        # 0.125 rounds to 0.15 and 0.5 rounds to 1. Tax of 0.115 rounds to 0.12.
        self.assertEqual(estimate_charges(rules, "buy", 100),
                         {"lines": {"service": .15, "venue": 1, "tax": .12}, "total": 1.27})
        self.assertEqual(estimate_charges(rules, "buy", 100, doubled=True),
                         {"lines": {"service": .30, "venue": 2, "tax": .24}, "total": 2.54})
        self.assertEqual(estimate_charges(rules, "sell", 100), {"lines": {}, "total": 0})

    def test_bounds_and_fixed_charge_apply_once_per_positive_fill(self):
        rules = profile({"name": "commission", "bps": 100, "fixed": 1, "minimum": 2,
                         "maximum": 5, "increment": .01})
        for notional, expected in [(0, 0), (1, 2), (165.5, 2.66), (500, 5)]:
            with self.subTest(notional=notional):
                self.assertEqual(estimate_charges(rules, "buy", notional)["total"], expected)
        checked = validate_charges(rules)
        self.assertEqual(checked, rules)
        rules["buy"][0]["fixed"] = 10
        self.assertEqual(checked["buy"][0]["fixed"], 1)

    def test_only_well_defined_nonnegative_currency_rules(self):
        fee = {"name": "commission", "increment": .01, "bps": 1}
        tax = dict(fee, name="tax", on=["commission"])
        invalid = [
            None, {}, profile(), dict(profile(fee), version=True), dict(profile(fee), version=2),
            dict(profile(fee), sell=None), dict(profile(fee), comment="unused"),
            profile({}), profile({"name": "charge", "fixed": 1}), profile(fee, fee),
            profile(tax, fee), profile(fee, tax, dict(tax, name="extra", on=["tax"])),
            profile(*[dict(fee, name=f"fee{i}") for i in range(17)]),
        ]
        for fields in [
            {"fixed": True}, {"bps": float("inf")}, {"increment": float("nan")},
            {"fixed": -1}, {"minimum": -1}, {"maximum": -1}, {"increment": 0},
            {"minimum": 3, "maximum": 2}, {"maximum": 1.001}, {"name": "line two"},
            {"on": []}, {"on": "commission"}, {"on": ["commission", "commission"]},
            {"on": [None]}, {"on": ["missing"]}, {"bps": 10001}, {"unknown": 1},
        ]:
            invalid.append(profile(fee, dict(fee, **{"name": "other", **fields})))
        for rules in invalid:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                validate_charges(rules)
        for side, amount in [("short", 1), ("buy", -1), ("sell", True), ("buy", float("inf"))]:
            with self.subTest(side=side, amount=amount), self.assertRaises(ValueError):
                estimate_charges(profile(fee), side, amount)
