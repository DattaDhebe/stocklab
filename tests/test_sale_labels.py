"""Exact local trade labels and narrowly reproducible receipt discrepancies."""

import json
import unittest
from decimal import ROUND_UP, Decimal, Inexact, localcontext

from stock_pick_lab.sale_labels import reconcile_price, sale_labels


def booked(buy="0.1", sell="0.3", paid="0.2", charged="0", income="0"):
    return sale_labels(buy_gross=Decimal(buy), sell_gross=Decimal(sell),
                       buy_cost=Decimal(paid), sell_cost=Decimal(charged),
                       settled_income=Decimal(income) if income is not None else None)


def receipt(**changes):
    return {"buy_price": Decimal(".1"), "sell_price": Decimal(".3"), "quantity": 1,
            "scale": Decimal(1), "buy_cost": Decimal(".2"), "sell_cost": Decimal(0), **changes}


class SaleLabelTests(unittest.TestCase):
    def test_exact_cancellation_even_when_price_rose(self):
        label = booked("1E-1", "0.3000", "0.1", ".1000", "-0.0")
        flat = {"result": "breakeven", "net_pnl": "0", "net_return_pct": 0.0}
        self.assertEqual(label, {"version": 1, "price_rise": True, "gross_price_pnl": "0.2",
                                 "charges": "0.2", "settled_income": "0", "price": flat, "economic": flat})
        self.assertFalse(booked("2", "2.00", "0")["price_rise"])
        json.dumps(label, allow_nan=False)

    def test_unsettled_income_cannot_be_credited_or_assumed_zero(self):
        pending = booked("100", "99.99", ".02", ".01", None)
        self.assertIsNone(pending["economic"])
        self.assertIsNone(pending["settled_income"])
        credited = booked("100", "99.99", ".02", ".01", ".04001")
        self.assertEqual(pending["price"], credited["price"])
        self.assertFalse(credited["price_rise"])
        self.assertEqual(credited["gross_price_pnl"], "-0.01")
        self.assertEqual(credited["charges"], "0.03")
        self.assertEqual(credited["price"]["result"], "loss")
        self.assertEqual(credited["price"]["net_pnl"], "-0.04")
        self.assertEqual(credited["economic"]["result"], "win")
        self.assertEqual(credited["economic"]["net_pnl"], "0.00001")
        self.assertAlmostEqual(credited["economic"]["net_return_pct"], .001 / 100.02)
        self.assertAlmostEqual(credited["price"]["net_return_pct"], -4 / 100.02)

    def test_tiny_amounts_survive_large_offsetting_notionals_and_host_rounding(self):
        tiny = "0." + "0" * 149 + "1"
        large = "1" + "0" * 50
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.rounding = ROUND_UP
            ctx.traps[Inexact] = True
            ctx.clear_flags()
            label = booked(large, large + tiny[1:], "2e-150", "0", "1e-150")
            self.assertFalse(ctx.flags[Inexact])
        self.assertTrue(label["price_rise"])
        self.assertEqual(label["gross_price_pnl"], tiny)
        self.assertEqual(label["price"]["net_pnl"], "-" + tiny)
        self.assertEqual(label["price"]["result"], "loss")
        self.assertEqual(label["economic"]["result"], "breakeven")
        self.assertLess(label["price"]["net_return_pct"], 0)

    def test_known_zero_sale_proceeds_and_positive_binary_residue(self):
        label = booked("1", "0.01", ".02", ".01", "1.02")
        self.assertEqual(label["price"], {"result": "loss", "net_pnl": "-1.02", "net_return_pct": -100.0})
        self.assertEqual(label["economic"]["result"], "breakeven")
        flat = booked(sell=".4", paid=".3", income=None)
        args = receipt(sell_price=Decimal(".4"), buy_cost=Decimal(".3"))
        self.assertEqual(reconcile_price(flat, "5.551115123125783e-17", **args), "legacy_binary64")
        self.assertEqual(flat["price"]["result"], "breakeven")
        self.assertIsNone(flat["economic"])

    def test_invalid_or_unsupported_amounts_never_yield_classifications(self):
        valid = {"buy_gross": Decimal(10), "sell_gross": Decimal(12), "buy_cost": Decimal(1),
                 "sell_cost": Decimal(0), "settled_income": Decimal(0)}
        for key in valid:
            for v in (True, 1, 0., "2", Decimal("-0.01"), Decimal("NaN"), Decimal("sNaN"),
                      Decimal("Infinity"), Decimal("1e999999"), Decimal("1e-999999")):
                with self.subTest(key=key, value=v), self.assertRaises(ValueError):
                    sale_labels(**{**valid, key: v})
        for key in ("buy_gross", "sell_gross"):
            with self.assertRaises(ValueError):
                sale_labels(**{**valid, key: Decimal(0)})
        with self.assertRaises(ValueError):
            booked("2", "1", "0", "1.01")
        for buy, sell in (("1e-400", "100"), ("1", "1." + "0" * 400 + "1")):
            with self.assertRaises(ValueError):
                booked(buy, sell, "0")

    def test_exact_numeric_equality_and_binary_sign_reversals_including_flat(self):
        self.assertEqual(reconcile_price(booked(), "-0.000e+1", **receipt()), "exact")
        self.assertEqual(reconcile_price(booked(), "-2.7755575615628914e-17", **receipt()), "legacy_binary64")
        # A real sub-cent gain becomes a loss under the older float subtraction.
        amount = "0.19999999999999999999"
        args = receipt(buy_cost=Decimal(amount))
        actual = booked(paid=amount)
        self.assertEqual(actual["price"]["result"], "win")
        self.assertEqual(reconcile_price(actual, "1.000e-20", **args), "exact")
        self.assertEqual(reconcile_price(actual, "-2.7755575615628914e-17", **args), "legacy_binary64")
        self.assertEqual(actual["price"]["result"], "win")
        for close in ("2.0000000000000001", "1.9999999999999999"):
            args = receipt(buy_price=Decimal(2), sell_price=Decimal(close), buy_cost=Decimal(0))
            self.assertEqual(reconcile_price(booked("2", close, "0"), "0", **args), "legacy_binary64")

    def test_only_one_quantity_scale_and_fee_order_is_accepted(self):
        args = receipt(buy_price=Decimal("1.1"), sell_price=Decimal("2.3"), quantity=3,
                       scale=Decimal(".01"), buy_cost=Decimal(".01"), sell_cost=Decimal(".026"))
        exact = booked(".033", ".069", ".01", ".026", ".05")
        self.assertEqual(reconcile_price(exact, "0", **args), "exact")
        self.assertEqual(reconcile_price(exact, "-1.0408340855860843e-17", **args), "legacy_binary64")
        for value in ("-6.938893903907228e-18", "-1.04083408558608431e-17", "0.05"):
            with self.assertRaises(ValueError):
                reconcile_price(exact, value, **args)
        # Even a reproducible discrepancy with unchanged sign is outside the exception.
        with self.assertRaises(ValueError):
            reconcile_price(booked(paid=".1"), "0.09999999999999998", **receipt(buy_cost=Decimal(".1")))

    def test_malformed_reports_inconsistent_labels_and_invalid_prices_are_rejected(self):
        label = booked()
        for value in ("", "0.0_0", "NaN", "+Infinity", " 0", "0\n", "0e", "0e99999999",
                      "0" * 10000, "٠", 0.0, None, Decimal(0)):
            with self.subTest(value=repr(value)[:30]), self.assertRaises(ValueError):
                reconcile_price(label, value, **receipt())
        for changes in ({"quantity": 0}, {"quantity": True}, {"quantity": 1.5}, {"scale": Decimal(0)},
                        {"scale": 1}, {"sell_price": Decimal("NaN")}, {"buy_price": Decimal("-0.1")},
                        {"buy_cost": Decimal(".21")}, {"sell_cost": Decimal(".1")}):
            with self.assertRaises(ValueError):
                reconcile_price(label, "0", **receipt(**changes))
        for bad in (None, {}, dict(label, price_rise=1), dict(label, version=True),
                    dict(label, price=dict(label["price"], result="win")), dict(label, charges="9")):
            with self.assertRaises(ValueError):
                reconcile_price(bad, "0", **receipt())
