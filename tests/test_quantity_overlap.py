"""Detect redundancy before portfolio decisions without changing the order size."""

import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.charges import ChargeSchedule
from stock_pick_lab.economics import _Terms
from stock_pick_lab.quantity_overlap import boundaries, minimum_lot


class ThresholdTests(unittest.TestCase):
    def test_exact_lots_and_strict_ties(self):
        self.assertEqual(minimum_lot(25, lambda q: q > 100)["first_passing"], 125)
        self.assertEqual(minimum_lot(25, lambda q: q > 100)["last_failing"], 100)
        self.assertIsNone(minimum_lot(1, lambda q: True)["last_failing"])
        self.assertIsNone(minimum_lot(1, lambda q: False)["first_passing"])
        self.assertEqual(minimum_lot(1, lambda q: q >= 2**31-1)["first_passing"], 2**31-1)
        with self.assertRaisesRegex(ValueError, "boolean"):
            minimum_lot(1, lambda q: 1)

    def test_overlap_and_unsupported_sizes(self):
        class Pools:
            def estimate(self, name, day, close, quantity, terms, rise):
                self.assert_stress(terms)
                p = Fraction(2, 5) if quantity <= 20 else Fraction(3, 5)
                return SimpleNamespace(probability=p if rise else None)

            @staticmethod
            def assert_stress(terms):
                assert terms.multiple == 2

        terms = _Terms(0, Decimal(1), 1, 0, 0)
        ticket = ChargeSchedule.compile({"version": 1, "buy": [],
                                         "sell": [{"name": "ticket", "fixed": 1, "increment": .01}]})
        terms = replace(terms, charges=ticket)
        row = {"ticker": "XNAS:ALPHA", "close": 100, "lot_size": 5, "volume": 100000}
        args = Pools(), "swing", date(2024, 5, 1), row, terms
        report = boundaries(*args, .05, Decimal(".75"), Decimal(".4"))
        self.assertEqual(report["status"], "stricter")
        self.assertEqual(report["ordinary"]["first_passing"], 5)
        self.assertEqual(report["stressed"]["first_passing"], 25)
        self.assertEqual(report["stressed"]["last_failing"], 20)
        self.assertEqual(boundaries(*args, .05, Decimal(0), Decimal(".4"))["status"], "unsupported")
        self.assertEqual(boundaries(*args, -.01, Decimal(".75"), Decimal(".4"))["status"], "ordinary_never")
        self.assertEqual(boundaries(*args, .0014, Decimal(".75"), Decimal(".4"))["status"], "already_covered")
        varied = ChargeSchedule.compile({"version": 1, "buy": [],
                                         "sell": [{"name": "rate", "bps": 10, "increment": 1}]})
        self.assertEqual(boundaries(*args[:-1], replace(terms, charges=varied), .05, Decimal(".75"),
                                    Decimal(".4"))["status"], "stepped_charges")
