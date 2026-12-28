"""An optional daily price ceiling must not depend on floating-point ties."""

import unittest
from datetime import date, timedelta
from decimal import Inexact, localcontext
from math import inf, nextafter

from stock_pick_lab.data import Bar
from stock_pick_lab.pick_dashboard import _page
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.research import Market


def series(name, last, first=100, *, days=202):
    start = date(2024, 1, 1)
    for i in range(-days, 0):
        close = last if i == -1 else first if i == -21 else 100 if i >= -50 else 95
        # Eleven unit ranges and two flat bars precede a three-unit move.
        high = last if i == -1 else close + int(-14 <= i <= -4)
        low = 100 if i == -1 else close
        yield Bar(start + timedelta(days=days+i), "XNAS", name, low, high, low, close, 20000)


def market(*rows):
    bars = [bar for args in rows for bar in series(*args)]
    return Market(bars, bars[-1].date, None)


class ExtensionTest(unittest.TestCase):
    def test_exact_tie_and_prior_close_one_step_either_side(self):
        for first, accepted in ((100, True), (nextafter(100, inf), True), (nextafter(100, 0), False)):
            with self.subTest(first=first), localcontext() as context:
                context.prec = 4
                context.traps[Inexact] = True
                tape = market(("ONE", 103, first))
                baseline = pick_stocks(tape)
                result = pick_stocks(tape, limit_extension=True)
                self.assertEqual(baseline, pick_stocks(tape, limit_extension=False))
                self.assertNotIn("extension_checks", baseline)
                self.assertEqual(baseline["matches"][0]["current"]["screen_status"], "WATCH")
                self.assertEqual(result["matched"], int(accepted))
                check = (result["matches"][0]["current"]["extension"] if accepted
                         else result["extension_checks"]["examples"][0])
                self.assertEqual(check["within_limit"], accepted)
                self.assertEqual(check["maximum_close"], 103 if accepted else nextafter(103, 0))
                self.assertFalse(result["verified_accuracy"])

    def test_signal_close_enters_range_but_not_the_prior_mean(self):
        result = pick_stocks(market(("ONE", 103), ("TWO", 104)), limit_extension=True)
        checks = result["extension_checks"]
        self.assertEqual((checks["examined"], checks["excluded"]), (2, 1))
        self.assertEqual(checks["reasons"], {"above_limit": 1})
        self.assertEqual(checks["examples"][0]["ticker"], "XNAS:TWO")
        self.assertAlmostEqual(checks["examples"][0]["maximum_close"], 100 + 3 * 15 / 14)
        self.assertEqual(result["entry_checks"]["examined"], 1)
        item, = result["matches"]
        self.assertEqual(item["current"]["extension"]["maximum_close"], 103)
        self.assertLess(item["previous"]["extension"]["maximum_close"], 103)

    def test_exclusions_precede_slot_allocation_and_keep_denominators(self):
        tape = market(("KEEP", 103), *((f"SKIP{i}", 104) for i in range(7)))
        before = pick_stocks(tape, limit=1)
        result = pick_stocks(tape, limit=1, limit_extension=True, affordable_first=True)
        self.assertEqual(result["direction_counts"], before["direction_counts"])
        self.assertEqual(result["extension_checks"]["excluded"], 7)
        self.assertEqual(len(result["extension_checks"]["examples"]), 5)
        self.assertEqual(result["affordability"]["reviewed"], 1)
        self.assertEqual(result["matches"][0]["ticker"], "XNAS:KEEP")

    def test_short_history_is_unavailable_and_flag_is_strict(self):
        bars = list(series("SHORT", 103, days=17))
        tape = Market(bars, bars[-1].date, None)
        with self.assertRaisesRegex(ValueError, "limit_extension"):
            pick_stocks(tape, limit_extension=1)
        result = pick_stocks(tape, ticker="XNAS:SHORT", limit_extension=True)
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["extension_checks"]["reasons"], {"unavailable": 1})

    def test_dashboard_distinguishes_a_rounded_tie_and_checks_totals(self):
        tape = market(("ONE", 103), ("TWO", 103, nextafter(100, 0)))
        result = pick_stocks(tape, limit_extension=True, affordable_first=True)
        page = _page(result)
        self.assertIn("1 of 2 excluded", page)
        self.assertIn("103 &gt; 102.99999999999999", page)
        result["extension_checks"]["excluded"] = 0
        with self.assertRaisesRegex(ValueError, "extension review"):
            _page(result)
