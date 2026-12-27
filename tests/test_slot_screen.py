"""Move through a dated stock screen only before any shared cash decision."""

import unittest
from copy import deepcopy
from decimal import Decimal

from stock_pick_lab.economics import _terms
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def screens():
    view = market(fixture(count=270))
    source = offer(view, 252)
    base = {k: v for k, v in source.items() if k not in ("original", "score", "rank", "expected_gross")}
    rows = []
    for n, vote in enumerate(("below_half", "kept", "kept", "kept", "kept", "kept", "kept", "kept"), 1):
        forecast = {"judgment": vote, "expected_gross": 0 if n == 3 else .08}
        rows.append(dict(base, ticker=f"XNAS:TEST{n}", issuer=f"demo{n}", screen_rank=n,
                         direction_probability=.4 if n < 8 else None, volume=80 if n == 2 else 100000,
                         horizons={"swing": forecast}))
    return view.at(252).market(selector="full"), rows


def original(rows):
    return [dict(r, rank=r["screen_rank"], original=r["horizons"]["swing"]["judgment"],
                 expected_gross=r["horizons"]["swing"]["expected_gross"]) for r in rows[:3]]


class SlotTests(unittest.TestCase):
    def run_screen(self, view, rows, *, detail=20, baseline=None, multiple=1):
        from stock_pick_lab.slot_screen import SlotScreen
        screen = SlotScreen(detail)
        terms = _terms(view, None, 100000, multiple)
        offers = screen.freeze(view, rows, "swing", original(rows) if baseline is None else baseline,
                               terms, Decimal(100000))
        return offers, screen.report()

    def test_three_lists_share_the_order_and_preserve_all_refusals(self):
        view, rows = screens()
        before = deepcopy(rows)
        offers, audit = self.run_screen(view, rows)
        self.assertEqual(rows, before)
        for name, ranks in (("original", [1, 2, 3]), ("qualified", [2, 3, 4]), ("affordable", [4, 5, 6])):
            self.assertEqual([r["screen_rank"] for r in offers[name]], ranks)
            self.assertEqual([r["rank"] for r in offers[name]], [1, 2, 3])
        data = audit["swing"]
        self.assertEqual(data["reviewed"], 8)
        self.assertEqual(data["reasons"], {"below_half": 1, "size_below_lot": 1, "cost_hurdle": 1,
                                           "selected": 3, "slot_limit": 1, "missing_direction": 1})
        self.assertEqual(data["details"][1]["quantity"], 0)
        self.assertEqual(data["details"][1]["sizing_limit"], "cash_or_volume")
        self.assertLess(Decimal(data["details"][2]["gain"]), 0)
        self.assertEqual(data["details"][3]["affordable"], 1)
        self.assertEqual(data["details"][3]["qualified"], 3)
        self.assertIsNone(data["details"][3]["original"])
        self.assertNotIn("quantity", offers["affordable"][0])
        self.assertEqual(audit["digest"], self.run_screen(view, rows, detail=0)[1]["digest"])
        self.assertFalse(self.run_screen(view, rows, detail=0)[1]["swing"]["details"])
        rows[-1]["direction_probability"] = .01
        self.assertNotEqual(audit["digest"], self.run_screen(view, rows)[1]["digest"])

    def test_refuse_changed_top_three_gross_or_rating_and_stressed_terms(self):
        view, rows = screens()
        for change in ({"original": "at_prior"}, {"rank": 2}, {"ticker": "XNAS:ELSE"}, {"expected_gross": .2},
                       {"sector": "different"}, {"sector_review": None}):
            frozen = original(rows)
            frozen[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_screen(view, rows, baseline=frozen)
        with self.assertRaises(ValueError):
            self.run_screen(view, rows, multiple=2)

    def test_missing_and_nonpositive_forecasts_cannot_fill_a_slot(self):
        view, rows = screens()
        rows[3]["horizons"]["swing"].update(judgment="abstained", expected_gross=None)
        rows[4]["horizons"]["swing"]["expected_gross"] = -1
        rows[5]["lot_size"] = 5000
        offers, audit = self.run_screen(view, rows)
        self.assertEqual([r["screen_rank"] for r in offers["affordable"]], [7])
        self.assertEqual(audit["swing"]["reasons"]["abstained"], 1)
        self.assertEqual(audit["swing"]["reasons"]["cost_hurdle"], 2)
        self.assertEqual(audit["swing"]["reasons"]["size_below_lot"], 2)

    def test_zero_quantity_from_stop_budget_is_distinct_from_lot_cost(self):
        view, rows = screens()
        rows[1].update(lot_size=1, volume=5000, close=7500, stop=6750)
        offers, audit = self.run_screen(view, rows)
        row = audit["swing"]["details"][1]
        self.assertEqual(row["sizing_limit"], "stop_budget")
        self.assertEqual(row["reason"], "size_below_lot")
        self.assertNotIn(2, [r["screen_rank"] for r in offers["affordable"]])
