"""Synthetic per-position bills, including sales sharing a purchase session."""

import json
import unittest
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal, Inexact, Rounded, localcontext

from stock_pick_lab import charges


def grouped(*lines):
    return {"version": 2, "buy": [], "sell": [], "session": list(lines)}


class SessionChargeTests(unittest.TestCase):
    def test_session_bounds_fixed_amount_and_tax_on_rounded_lines(self):
        profile = grouped(
            {"name": "venue", "bps": 10, "fixed": .025, "minimum": .2, "maximum": .25, "increment": .05},
            {"name": "processing", "fixed": .5, "increment": 1},
            {"name": "tax", "bps": 1000, "on": ["venue", "processing"], "increment": .01},
        )
        profile["buy"] = [{"name": "order", "fixed": .30, "increment": .01}]
        profile["sell"] = [{"name": "order", "fixed": .45, "increment": .01}]
        self.assertEqual(charges.validate_charges(profile), profile)
        # At 100, minimum 0.20 and processing 1 incur tax of 0.12. At 200,
        # 0.225 rounds up to 0.25 so tax becomes 0.13. Charge only the increase.
        joined = charges.estimate_round_trip(profile, 100, 100, same_session=True)
        self.assertEqual(joined, {
            "buy": {"lines": {"order": .3, "venue": .2, "processing": 1, "tax": .12}, "total": 1.62},
            "sell": {"lines": {"order": .45, "venue": .05, "processing": 0, "tax": .01}, "total": .51},
            "total": 2.13,
        })
        separate = charges.estimate_round_trip(profile, 100, 100, same_session=False)
        self.assertEqual(separate["buy"], joined["buy"])
        self.assertEqual(separate["sell"], charges.estimate_charges(profile, "sell", 100))
        self.assertEqual(separate["total"], 3.39)
        stress = charges.estimate_round_trip(profile, 100, 100, same_session=True, doubled=True)
        self.assertEqual(stress["sell"]["lines"], {"order": .9, "venue": .1, "processing": 0, "tax": .02})
        self.assertEqual(stress["total"], 4.26)
        # Beyond the session cap only the independent sell fee changes the bill.
        capped = charges.estimate_round_trip(profile, 500, 500, same_session=True)
        self.assertEqual(capped["sell"]["total"], .45)
        json.dumps(stress, allow_nan=False)

    def test_currency_rounding_applies_to_combined_notional(self):
        for step, buy, sell in [(1, 250, 250), (.05, 24, 1), (.01, 4, 4), (.001, .3, .2)]:
            with self.subTest(increment=step):
                profile = grouped({"name": "levy", "bps": 10, "increment": step})
                together = charges.estimate_round_trip(profile, buy, sell, same_session=True)
                self.assertEqual(together["buy"]["total"], 0)
                self.assertEqual(together["sell"]["total"], step)
                self.assertEqual(together["total"], step)
                self.assertEqual(charges.estimate_round_trip(profile, buy, sell, same_session=False)["total"], 0)

    def test_increment_is_difference_of_complete_nominal_bills(self):
        profile = grouped({"name": "venue", "bps": 10, "increment": 1},
                          {"name": "tax", "bps": 1000, "on": ["venue"], "increment": 1})
        schedule = charges.ChargeSchedule.compile(profile)
        # At 4100, the rounded fee is 4, tax 0. At 4600, the fee is 5 and tax 1.
        # Tax on only the fee increment would lose the one-unit tax increase.
        sale = schedule.sale_after_buy(Decimal(4100), Decimal(500))
        self.assertEqual(sale.report(), {"lines": {"venue": 1, "tax": 1}, "total": 2})
        self.assertEqual(schedule.sale_after_buy(Decimal(4100), Decimal(500), 2).total, Decimal(4))
        self.assertEqual(schedule.sale_after_buy(Decimal(0), Decimal(500)),
                         schedule.assess("sell", Decimal(500)))
        self.assertEqual(schedule.sale_after_buy(Decimal(4100), Decimal(0)).report(), {"lines": {}, "total": 0})

    def test_caller_precision_and_rounding_cannot_move_a_threshold(self):
        profile = grouped({"name": "levy", "bps": 10000, "increment": 1})
        near = Decimal("0.2" + "9" * 90)
        for mode in (ROUND_CEILING, ROUND_DOWN):
            with self.subTest(mode=mode), localcontext() as context:
                context.clear_flags()
                context.prec = 2
                context.rounding = mode
                context.Emin, context.Emax, context.clamp = -2, 2, 1
                context.traps[Inexact] = context.traps[Rounded] = True
                schedule = charges.ChargeSchedule.compile(profile)
                self.assertEqual(schedule.sale_after_buy(Decimal(".2"), near).total, 0)
                self.assertEqual(schedule.sale_after_buy(Decimal(".2"), Decimal(".3")).total, 1)
                other = grouped({"name": "commission", "bps": 123.456, "minimum": .03,
                                 "maximum": 6000, "increment": .03})
                # 10000 * .0123456 = 123.456 rounds to 123.45, then 2 * 123.456 to 246.90.
                trip = charges.estimate_round_trip(other, 10000, 10000, same_session=True)
                self.assertEqual(trip["total"], 246.9)
                self.assertEqual((context.prec, context.rounding), (2, mode))
                self.assertFalse(context.flags[Inexact] or context.flags[Rounded])

    def test_version_one_and_empty_sides_never_imply_a_shared_line(self):
        legacy = {"version": 1, "buy": [{"name": "charge", "fixed": 2, "increment": 1}],
                  "sell": [{"name": "charge", "fixed": 3, "increment": 1}]}
        for same in (True, False):
            trip = charges.estimate_round_trip(legacy, 100, 90, same_session=same)
            self.assertEqual(trip["total"], 5)
            self.assertEqual(trip["sell"], charges.estimate_charges(legacy, "sell", 90))
        profile = grouped({"name": "service", "fixed": 1, "increment": 1})
        for buy, sell, expected in [(0, 0, 0), (0, 10, 1), (10, 0, 1), (10, 10, 1)]:
            self.assertEqual(charges.estimate_round_trip(profile, buy, sell, same_session=True)["total"],
                             expected)

    def test_schema_rejects_ambiguous_names_or_references_across_groups(self):
        line = {"name": "fee", "fixed": 1, "increment": 1}
        tax = {"name": "tax", "bps": 500, "on": ["fee"], "increment": .01}
        good = grouped(line)
        for profile in [
            grouped(), dict(good, session=None), dict(good, version=1), dict(good, version=3),
            dict(good, version=2.0), dict(good, extra=None), {"version": 2, "buy": [line], "sell": []},
            dict(good, buy=[line]), dict(good, sell=[line]), dict(good, buy=[tax]),
            dict(grouped(tax), sell=[line]), grouped(line, line), grouped(line, tax, tax),
        ]:
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                charges.validate_charges(profile)
        detached = charges.validate_charges(good)
        good["session"][0]["fixed"] = 200
        self.assertEqual(detached["session"][0]["fixed"], 1)

    def test_bounded_amounts_and_explicit_boolean_switches(self):
        profile = grouped({"name": "fee", "fixed": 1, "increment": 1})
        schedule = charges.ChargeSchedule.compile(profile)
        maximum = 10**24
        self.assertEqual(charges.estimate_round_trip(profile, maximum, maximum, same_session=True)["total"], 1)
        for amount in (True, -1, float("nan"), float("inf"), "100", maximum + 1):
            for buy, sell in ((amount, 10), (10, amount)):
                with self.subTest(amount=amount), self.assertRaises(ValueError):
                    charges.estimate_round_trip(profile, buy, sell, same_session=True)
        for kwargs in ({"same_session": 0}, {"same_session": None}, {"same_session": False, "doubled": 1}):
            with self.assertRaises(ValueError):
                charges.estimate_round_trip(profile, 1, 2, **kwargs)
        for amount in (Decimal("NaN"), Decimal("Infinity"), Decimal(-1), Decimal("1e9999")):
            with self.assertRaises(ValueError):
                schedule.sale_after_buy(amount, Decimal(1))
            with self.assertRaises(ValueError):
                schedule.sale_after_buy(Decimal(1), amount)
        for multiple in (0, -1, 3, True, 2.0):
            with self.assertRaises(ValueError):
                schedule.sale_after_buy(Decimal(10), Decimal(20), multiple)
