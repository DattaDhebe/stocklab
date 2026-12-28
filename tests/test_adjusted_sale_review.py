"""Cross-check adjusted protection and purchase basis on fictional paper lots."""

import unittest
from copy import deepcopy
from fractions import Fraction
from math import inf, nextafter
from unittest.mock import patch

from stock_pick_lab.horizon_sale import _Position, replay_sale
from stock_pick_lab.sale_integrity import check_receipt
from tests import test_sale_chain
from tests.test_bonus_outcomes import _bonus
from tests.test_horizon_sale import action, bar, history, inputs
from tests.test_sale_integrity import _funded


def _sequence():
    data = history()
    action(data, 2, kind="split", numerator=2, denominator=1)
    bar(data, 2, open=50, high=51, low=49, close=50)
    action(data, 3, kind="split", numerator=2, denominator=1)
    bar(data, 3, open=25, high=28, low=24.5, close=26)
    return data


class AdjustedProtectionTests(unittest.TestCase):
    def test_repeated_split_cannot_shift_a_level_by_one_display_step(self):
        result = replay_sale(*inputs(_sequence()))
        self.assertEqual(result["reason"], "target")
        for key in ("stop", "target"):
            for direction in (0, inf):
                forged = deepcopy(result)
                first = forged["adjustments"][0]
                first[key] = nextafter(first[key], direction)
                with self.subTest(key=key, direction=direction), self.assertRaisesRegex(ValueError, "protection"):
                    check_receipt(forged)

    def test_recurring_levels_round_only_for_display_after_split_and_dividend(self):
        data = history()
        action(data, 2, kind="split", numerator=3, denominator=1)
        bar(data, 2, open=33, high=35, low=33, close=34)
        paid = data["sessions"][202]
        action(data, 3, kind="dividend", amount=.1, pay_date=paid["date"], settled_at=paid["close"])
        bar(data, 3, open=33, high=37, low=33, close=36)
        stop = Fraction(96) - Fraction(1, 7)
        levels = stop, 300 - 2 * stop
        lot, result, _ = _funded(data, levels=levels)
        self.assertEqual(lot.sale(result)["reason"], "target")
        for key, value in zip(("stop", "target"), levels, strict=True):
            self.assertEqual(result["adjustments"][1][key], float(value / 3 - Fraction(1, 10)))
        check_receipt(result, funded=True)

    def test_reversing_a_split_must_restore_the_same_original_level(self):
        data = history()
        action(data, 2, kind="split", numerator=3, denominator=1)
        bar(data, 2, open=33, high=35, low=33, close=34)
        action(data, 3, kind="split", numerator=1, denominator=3)
        bar(data, 3, high=109)
        result = replay_sale(*inputs(data))
        self.assertEqual([s["stop"] for s in result["adjustments"]], [32, 96])
        # Either displayed stop could follow a rounded 32 in isolation.
        # Only 96 is consistent with the complete path through both splits.
        result["adjustments"][-1]["stop"] = result["attempts"][-1]["stop"] = nextafter(96, inf)
        with self.assertRaisesRegex(ValueError, "protection"):
            check_receipt(result)

    def test_exact_midpoint_levels_survive_even_rounding_at_every_step(self):
        for start in (96, nextafter(96, inf)):
            stop = (Fraction(start) + Fraction(nextafter(start, inf))) / 2
            result = replay_sale(*inputs(_sequence(), levels=(stop, 300 - 2 * stop)))
            self.assertEqual(result["adjustments"][-1]["stop"], float(stop / 4))
            check_receipt(result)

    def test_execution_binds_original_ratio_even_when_its_value_is_unchanged(self):
        ordinary = _Position.settle

        def replace_terms(position, *args, **kwargs):
            sale = ordinary(position, *args, **kwargs)
            sale["adjustments"][0].update(numerator=4, denominator=2)
            return sale

        with patch.object(_Position, "settle", replace_terms), self.assertRaisesRegex(ValueError, "adjustment"):
            replay_sale(*inputs(_sequence()))

    def test_detached_split_must_use_supported_receipt_terms(self):
        result = replay_sale(*inputs(_sequence()))
        first = result["adjustments"][0]
        first.update(numerator=10**9, denominator=500_000_000)
        check_receipt(result)
        first.update(numerator=2 * 10**9, denominator=10**9)
        with self.assertRaisesRegex(ValueError, "ratio"):
            check_receipt(result)

    def test_funded_review_rejects_rewritten_original_levels_and_adjusted_marks(self):
        lot, result, _ = _funded(_sequence())
        # Change the stop consistently on the detached copy and the mutable
        # result. Neither of them is the original protection instruction.
        for sale in (result, lot.position._lot.result):
            sale["initial_stop"] = 95.9
            for step in sale["adjustments"]:
                step["stop"] = 95.9 * result["quantity"] / step["shares_after"]
            sale["attempts"][-1]["stop"] = sale["adjustments"][-1]["stop"]
        lot.position._lot.stop = Fraction("95.9") / 4
        lot.position._lot.execution_trace[-1]["stop"] = result["attempts"][-1]["stop"]
        with self.assertRaisesRegex(ValueError, "original|adjustment"):
            lot.sale(result)


class PaperBasisTests(unittest.TestCase):
    def setUp(self):
        self.case = c = test_sale_chain.SaleChainTests()
        self.addCleanup(c.doCleanups)
        c.setUp()

    def test_missing_purchase_inventory_remains_disputed_before_exit_is_visible(self):
        c = self.case
        self.assertEqual(c.audit(2)["states"], {"open": 1})
        del c.days[1]["actions_reviewed_at"]
        for index in (2, 4):
            result = c.audit(index)
            self.assertEqual(result["states"], {"unavailable": 1})
            self.assertEqual(result["details"][0]["reason"], "actions_unknown")
            self.assertIsNone(result["details"][0]["sale_labels"])

    def test_entry_bonus_blocks_open_status_only_after_notice_becomes_visible(self):
        c = self.case
        before = c.audit(1)
        _bonus(c.data, 1)
        c.data["actions"][0]["known_at"] = c.days[2]["open"]
        self.assertEqual(c.audit(1), before)
        self.assertEqual(c.audit(2)["details"][0]["reason"], "actions_unknown")
        _bonus(c.data, 1)
        self.assertEqual(c.audit(2)["details"][0]["reason"], "unsupported_action")
        _bonus(c.data, 0)
        self.assertEqual(c.audit(2)["states"], {"open": 1})
