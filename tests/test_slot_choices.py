"""Fictional daily comparisons of three affordable slots before portfolio allocation."""

import unittest
from copy import deepcopy
from decimal import Decimal

from stock_pick_lab.economics import _terms
from stock_pick_lab.slot_screen import SlotScreen
from tests.test_slot_screen import original, screens


def pool(*moves):
    view, rows = screens()
    rows = rows[:len(moves)]
    for row, move in zip(rows, moves, strict=True):
        row.update(volume=100000, direction_probability=.7)
        row["horizons"]["swing"].update(judgment="kept", expected_gross=move)
    return view, rows


def freeze(screen, view, rows):
    return screen.freeze(view, rows, "swing", original(rows), _terms(view, None, 100000), Decimal(100000))


class SlotChoiceTests(unittest.TestCase):
    def test_priority_and_membership_require_different_pool_sizes(self):
        for count in range(6):
            with self.subTest(count=count):
                view, rows = pool(*([.08] * count))
                # A gain tie must preserve screen rank even when ticker order disagrees.
                for row, suffix in zip(rows, range(count, 0, -1), strict=True):
                    row["ticker"] = f"XNAS:TEST{suffix}"
                screen = SlotScreen(0)
                freeze(screen, view, rows)
                self.assertTrue(all(type(n) is int for n in screen.report()["swing"]["choices"]["all"].values()))
                self.assertEqual(screen.report()["swing"]["choices"], {"all": {
                    "dates": 1, "eligible": count, "priority_dates": int(count >= 2),
                    "membership_dates": int(count > 3), "list_changed": 0, "order_only": 0,
                    "membership_changed": 0, "replacements": 0,
                }})

    def test_split_counts_only_the_changed_dates_and_all_replacements(self):
        view, order = pool(.04, .09)
        _, changed = pool(.04, .05, .06, .11, .10)
        screen = SlotScreen(0, split_on=view.as_of)
        freeze(screen, view.at(250).market(selector="full"), [])
        freeze(screen, view.at(251).market(selector="full"), order)
        choices = freeze(screen, view, changed)
        self.assertEqual([r["screen_rank"] for r in choices["affordable"]], [1, 2, 3])
        self.assertEqual(screen.report()["swing"]["choices"], {
            "earlier": {"dates": 2, "eligible": 2, "priority_dates": 1, "membership_dates": 0,
                        "list_changed": 1, "order_only": 1, "membership_changed": 0, "replacements": 0},
            "later": {"dates": 1, "eligible": 5, "priority_dates": 1, "membership_dates": 1,
                      "list_changed": 1, "order_only": 0, "membership_changed": 1, "replacements": 2},
        })

    def test_exact_projected_gain_breaks_a_display_tie_without_reordering_offers(self):
        view, rows = pool(.08, .03, .03, .030000000000000002)
        before = deepcopy(rows)
        full, bounded, hidden = SlotScreen(4), SlotScreen(2), SlotScreen(0)
        offers = freeze(full, view, rows)
        report = full.report()
        details = report["swing"]["details"]
        self.assertEqual(float(details[1]["gain"]), float(details[3]["gain"]))
        self.assertLess(Decimal(details[1]["gain"]), Decimal(details[3]["gain"]))
        self.assertEqual([r["gain_rank"] for r in details], [1, 3, 4, 2])
        self.assertEqual([r["affordable"] for r in details], [1, 2, 3, None])
        self.assertEqual(report["swing"]["choices"]["all"]["replacements"], 1)
        for name in ("original", "qualified", "affordable"):
            self.assertEqual([r["screen_rank"] for r in offers[name]], [1, 2, 3])
            self.assertTrue(all("gain_rank" not in r for r in offers[name]))
        for screen, limit in ((bounded, 2), (hidden, 0)):
            self.assertEqual(freeze(screen, view, rows), offers)
            other = screen.report()
            self.assertEqual(other["swing"]["details"], details[:limit])
            self.assertEqual(other["swing"]["choices"], report["swing"]["choices"])
            self.assertEqual(other["digest"], report["digest"])
        self.assertEqual(rows, before)

    def test_cash_gain_uses_size_and_omits_infeasible_and_abstaining_names(self):
        view, rows = screens()
        # Fourth has the largest gross move but can buy just one share.
        rows[3]["horizons"]["swing"]["expected_gross"] = .25
        rows[3]["volume"] = 100
        screen = SlotScreen(8)
        offers = freeze(screen, view, rows)
        result = screen.report()["swing"]
        self.assertEqual([r["gain_rank"] for r in result["details"]], [None, None, None, 4, 1, 2, 3, None])
        self.assertEqual([r["screen_rank"] for r in offers["affordable"]], [4, 5, 6])
        self.assertEqual(result["choices"]["all"], {
            "dates": 1, "eligible": 4, "priority_dates": 1, "membership_dates": 1,
            "list_changed": 1, "order_only": 0, "membership_changed": 1, "replacements": 1,
        })

    def test_horizons_do_not_share_choices_or_gain_ranks(self):
        view, rows = pool(.09, .08, .07, .06)
        for row, move in zip(rows, (.08, .09, .07, .06), strict=True):
            row["horizons"]["positional"] = {"judgment": "kept", "expected_gross": move}
        screen = SlotScreen(4)
        freeze(screen, view, rows)
        baseline = [dict(r, expected_gross=r["horizons"]["positional"]["expected_gross"]) for r in original(rows)]
        screen.freeze(view, rows, "positional", baseline, _terms(view, None, 100000), Decimal(100000))
        result = screen.report()
        self.assertEqual(result["swing"]["choices"]["all"]["list_changed"], 0)
        self.assertEqual([r["gain_rank"] for r in result["swing"]["details"]], [1, 2, 3, 4])
        self.assertEqual([r["gain_rank"] for r in result["positional"]["details"]], [2, 1, 3, 4])
        self.assertEqual(result["positional"]["choices"]["all"], {
            "dates": 1, "eligible": 4, "priority_dates": 1, "membership_dates": 1,
            "list_changed": 1, "order_only": 1, "membership_changed": 0, "replacements": 0,
        })

    def test_nested_forecast_is_independent_in_each_returned_list(self):
        view, rows = pool(.08, .06, .09)
        before = deepcopy(rows)
        screen = SlotScreen(4)
        lists = freeze(screen, view, rows)
        audit = deepcopy(screen.report())
        for index, name in enumerate(("affordable", "qualified", "original")):
            lists[name][index]["forecast"].clear()
            for sibling in lists.keys() - {name}:
                self.assertEqual(lists[sibling][index]["forecast"], before[index]["horizons"]["swing"])
        self.assertEqual(rows, before)
        self.assertEqual(screen.report(), audit)
