"""Independent double-invoice admission before a paper account can reserve cash."""

import unittest
from copy import deepcopy
from decimal import Decimal, localcontext

from stock_pick_lab.economics import _terms
from stock_pick_lab.slot_screen import SlotScreen
from stock_pick_lab.slot_stress import StressScreen
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_slot_screen import original, screens


def freeze(view, rows, limit=100, split=None):
    base, stress = SlotScreen(limit, split), StressScreen(limit, split)
    args = view, rows, "swing", original(rows), _terms(view, None, 100000, 1), Decimal(100000)
    chosen = base.freeze(*args, stress=stress)
    regular = SlotScreen(limit, split)
    old = regular.freeze(*args)
    assert base.report() == regular.report() and all(old[k] == chosen[k] for k in old)
    return chosen, stress.report()


def single(rule, gross):
    data = fixture(count=270)
    data.update(cost_bps=0, charges={"version": 1, "buy": [], "sell": [{"name": "venue", **rule}]})
    view = market(data).at(252).market(selector="full")
    row = screens()[1][0]
    row.update(close=100, stop=98, volume=100, lot_size=1,
               horizons={"swing": {"judgment": "kept", "expected_gross": gross}})
    return freeze(view, [row])


class StressScreenTests(unittest.TestCase):
    def test_ordinary_controls_and_decision_denominators_remain_separate(self):
        view, rows = screens()
        before = deepcopy(rows)
        choices, report = freeze(view, rows)
        self.assertEqual(before, rows)
        self.assertEqual(choices["guarded"], choices["affordable"])
        self.assertFalse(report["training_allowed"] or report["purchase_probability_used"])
        counts = report["swing"]["cohorts"]["all"]
        self.assertEqual((counts["dates"], counts["positive"], counts["normal"], counts["both"]), (1, 6, 4, 4))
        self.assertEqual(counts["neither"], 2)
        self.assertEqual(counts["doubled_zero"], 1)
        self.assertEqual(counts["doubled_unprofitable"], 1)
        self.assertEqual([x["screen_rank"] for x in choices["ranked"]], [4, 5, 6])
        self.assertEqual([x["rank"] for x in choices["ranked"]], [1, 2, 3])
        choices["ranked"][0]["forecast"]["expected_gross"] = -1
        choices["guarded"][0]["forecast"]["expected_gross"] = 0
        for name in ("affordable", "rescreened"):
            self.assertEqual(choices[name][0]["forecast"]["expected_gross"], .08)
        self.assertEqual(rows, before)

    def test_rank_four_changes_membership_even_when_details_are_hidden(self):
        view, rows = screens()
        rows[6]["horizons"]["swing"]["expected_gross"] = .13
        chosen, full = freeze(view, rows, split=view.as_of)
        with localcontext(prec=6):
            small, hidden = freeze(view, rows, limit=0, split=view.as_of)
        self.assertEqual(chosen, small)
        self.assertEqual(full["digest"], hidden["digest"])
        self.assertEqual(hidden["swing"]["details"], [])
        self.assertEqual(hidden["swing"]["omitted"], 6)
        self.assertEqual([x["screen_rank"] for x in chosen["ranked"]], [7, 4, 5])
        self.assertEqual([x["screen_rank"] for x in chosen["rescreened"]], [4, 5, 6])
        counts = full["swing"]["cohorts"]
        self.assertEqual((counts["earlier"]["dates"], counts["later"]["membership_changed"]), (0, 1))
        lead = next(d for d in full["swing"]["details"] if d["ranked"] == 1)
        self.assertEqual(lead["screen_rank"], 7)
        self.assertEqual(lead["score"], min((lead[k]["gain"] for k in ("normal", "doubled")), key=Decimal))
        rows[6]["horizons"]["swing"]["expected_gross"] = .14
        self.assertNotEqual(full["digest"], freeze(view, rows, 0, view.as_of)[1]["digest"])

    def test_rounding_can_admit_a_candidate_only_under_the_higher_schedule(self):
        chosen, report = single({"bps": 50, "increment": 1}, .006)
        row, = report["swing"]["details"]
        self.assertLess(Decimal(row["normal"]["gain"]), 0)
        self.assertGreater(Decimal(row["doubled"]["gain"]), 0)
        self.assertEqual(report["swing"]["cohorts"]["all"]["doubled_only"], 1)
        self.assertIsNone(row["score"])
        self.assertFalse(any(chosen[k] for k in ("guarded", "rescreened", "ranked")))

    def test_reject_exact_break_even_then_accept_positive_fraction(self):
        rule = {"fixed": .3975025, "increment": .0000001}
        for gross, passing in ((.01, False), (.010000000000000002, True)):
            with self.subTest(gross=gross):
                chosen, report = single(rule, gross)
                row, = report["swing"]["details"]
                self.assertEqual(row["normal"]["quantity"], 1)
                self.assertEqual(Decimal(row["doubled"]["gain"]),
                                 Decimal("0.000000000000000198801") if passing else 0)
                self.assertEqual(len(chosen["guarded"]), 1)
                self.assertEqual(bool(chosen["rescreened"]), passing)
                self.assertEqual(bool(chosen["ranked"]), passing)
                self.assertEqual(report["swing"]["cohorts"]["all"]["normal_only"], int(not passing))

    def test_weak_early_name_can_be_replaced_only_before_slots_freeze(self):
        view, rows = screens()
        rows[3]["horizons"]["swing"]["expected_gross"] = .004
        chosen, report = freeze(view, rows)
        self.assertEqual([x["screen_rank"] for x in chosen["guarded"]], [4, 5, 6])
        self.assertEqual([x["screen_rank"] for x in chosen["rescreened"]], [5, 6, 7])
        counts = report["swing"]["cohorts"]["all"]
        self.assertEqual((counts["dropped"], counts["added"]), (1, 1))
        self.assertEqual(counts["membership_changed"], 0)
