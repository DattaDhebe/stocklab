"""Hypothetical ex-date arithmetic on invented listings and local charge schedules."""

import json
import unittest
from dataclasses import replace
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.action_scenario import action_scenario
from stock_pick_lab.charges import ChargeSchedule
from stock_pick_lab.economics import _Terms

D = Decimal
TERMS = _Terms(20, D("0.01"), 1, 300, 5)


def scenario(terms=TERMS, **changes):
    args = {"quantity": 200, "lot_size": 100, "numerator": 1, "denominator": 2,
            "previous_close": 1500, "close": 1000, "high": 1200,
            "cash": D("600"), "income": D("13.50"), "control_cash": D("4200")}
    return action_scenario(terms, **{**args, **changes})


class ActionScenarioTests(unittest.TestCase):
    def test_extra_units_and_one_scaled_sale_keep_booked_income_separate(self):
        result = scenario()
        self.assertEqual(result["status"], "conditional")
        self.assertIsNone(result["reason"])
        self.assertEqual(result["conditional_quantity"], 300)
        self.assertEqual(result["raw_change_pct_exact"], "-100/3")
        self.assertAlmostEqual(result["raw_change_pct"], -100 / 3)
        self.assertEqual((result["adjusted_change_pct_exact"], result["adjusted_change_pct"]), ("0", 0))
        # Local proceeds are 300 x 1200 x .01. Five basis points of slippage
        # precede the 15 basis point sale charge. Entry fees were already paid.
        self.assertEqual(result["gross_proceeds"], "3600")
        self.assertEqual(result["slippage"], "1.8")
        self.assertEqual(result["charges"], "5.3973")
        self.assertEqual(result["net_proceeds"], "3592.8027")
        self.assertEqual(result["conditional_cash"], "4206.3027")
        self.assertEqual(result["required_proceeds"], "3586.5")
        self.assertEqual(result["shortfall"], "-6.3027")
        self.assertTrue(result["at_least_control"])
        self.assertFalse(result["credited"] or result["execution_verified"])
        json.dumps(result, allow_nan=False)

    def test_one_sale_invoice_including_session_fees_no_purchase_charge(self):
        schedule = ChargeSchedule.compile({
            "version": 2, "buy": [{"name": "entry", "fixed": 800, "increment": .01}],
            "sell": [{"name": "sale", "fixed": 4, "increment": .01},
                     {"name": "levy", "bps": 20, "increment": .01}],
            "session": [{"name": "daily", "fixed": 3.5, "increment": .01}],
        })
        terms = _Terms(0, D(".01"), 1, 0, 0, charges=schedule)
        ordinary, stress = scenario(terms), scenario(replace(terms, multiple=2))
        self.assertEqual((ordinary["charges"], ordinary["net_proceeds"]), ("14.7", "3583.5"))
        self.assertEqual((stress["charges"], stress["net_proceeds"]), ("29.38", "3567.02"))
        self.assertEqual((ordinary["shortfall"], stress["shortfall"]), ("3", "19.48"))
        self.assertFalse(ordinary["at_least_control"] or stress["at_least_control"])

    def test_unsettled_control_does_not_become_a_zero_cash_target(self):
        result = scenario(control_cash=None)
        self.assertEqual(result["conditional_cash"], "4206.3027")
        for key in ("required_proceeds", "shortfall", "at_least_control"):
            self.assertIsNone(result[key])
        self.assertEqual(scenario(control_cash=D("590"))["required_proceeds"], "-23.5")
        self.assertTrue(scenario(control_cash=D("4206.3027"))["at_least_control"])

    def test_exact_zero_proceeds_and_known_zero_control_are_both_distinct_from_missing(self):
        schedule = ChargeSchedule.compile({"version": 1, "buy": [],
                                           "sell": [{"name": "fee", "fixed": 1.999, "increment": .001}]})
        terms = _Terms(0, D(1), 1, 0, 0, charges=schedule)
        result = scenario(terms, quantity=1, lot_size=1, previous_close=2, close=1, high=1,
                          numerator=1, denominator=1, cash=D(0), income=D(0), control_cash=D(0))
        self.assertEqual(result["conditional_quantity"], 2)
        self.assertEqual(result["status"], "conditional")
        self.assertEqual(result["net_proceeds"], "0")
        self.assertEqual(result["shortfall"], "0")
        self.assertTrue(result["at_least_control"])

    def test_mixed_charge_sources_are_invalid_even_if_the_holding_cannot_be_sold(self):
        schedule = ChargeSchedule.compile({"version": 1, "buy": [],
                                           "sell": [{"name": "fee", "fixed": 1, "increment": 1}]})
        with self.assertRaises(ValueError):
            scenario(replace(TERMS, charges=schedule), quantity=1)

    def test_price_ratios_and_cash_comparisons_preserve_small_differences(self):
        close = 10.000000000000002
        with localcontext() as ctx:
            ctx.prec = 4
            ctx.traps[Inexact] = True
            result = scenario(previous_close=15, close=close, control_cash=D("4206.302700000000000000000000001"))
        self.assertEqual(Fraction(result["adjusted_change_pct_exact"]), Fraction(1, 50_000_000_000_000))
        self.assertEqual(result["shortfall"], "0.000000000000000000000000001")
        self.assertFalse(result["at_least_control"])

    def test_untradeable_units_or_excessive_disposal_cost_never_create_a_credit(self):
        expensive = ChargeSchedule.compile({"version": 1, "buy": [],
                                            "sell": [{"name": "fee", "fixed": 5000, "increment": 1}]})
        cases = [(TERMS, {"quantity": 1, "lot_size": 1}, "fractional_shares"),
                 (TERMS, {"quantity": 100}, "lot_mismatch"),
                 (TERMS, {"quantity": 50, "numerator": 1, "denominator": 1}, "lot_mismatch"),
                 (_Terms(0, D(".01"), 1, 0, 0, charges=expensive), {}, "negative_proceeds")]
        for terms, changes, reason in cases:
            with self.subTest(reason=reason):
                result = scenario(terms, **changes)
                self.assertEqual((result["status"], result["reason"]), ("unavailable", reason))
                self.assertEqual(result["adjusted_change_pct"], 0 if changes.get("denominator") != 1 else 100 / 3)
                for name in ("net_proceeds", "conditional_cash", "shortfall", "at_least_control"):
                    self.assertIsNone(result[name])
                self.assertFalse(result["credited"] or result["execution_verified"])

    def test_invalid_prices_ratios_balances_and_terms_are_rejected(self):
        for key, value in (("high", 999), ("close", 0), ("previous_close", True), ("close", float("nan")),
                           ("high", float("inf")), ("quantity", 0), ("lot_size", 0), ("numerator", -1),
                           ("denominator", 0), ("quantity", True), ("numerator", 1.0), ("income", D("-1")),
                           ("income", 0), ("control_cash", D("NaN")), ("cash", D("Infinity")), ("cash", D("-2"))):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                scenario(**{key: value})
        for changes in ({"scale": D(0)}, {"multiple": True}, {"multiple": 3},
                        {"sell_tax_bps": -1}, {"bps": None}, {"bps": True}):
            with self.subTest(terms=changes), self.assertRaises(ValueError):
                scenario(replace(TERMS, **changes))
