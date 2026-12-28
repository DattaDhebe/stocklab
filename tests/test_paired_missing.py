"""Observed sales, missing outcomes and same-date overlaps on frozen lists."""

import json
import tempfile
import unittest
from datetime import date
from fractions import Fraction
from pathlib import Path

from stock_pick_lab.paired_orders import PairedOrders
from stock_pick_lab.ranking import review_ranking
from tests.test_ranking import example, unknown

A, B, C, D, E = ("XLON:" + s for s in "ABCDE")
FIRST = date(2023, 12, 19)
SECOND = date(2023, 12, 20)
LATER = date(2024, 1, 4)
UNKNOWN = {"status": "unresolved", "net": None, "principal": None}
REFUSED = {"status": "unfilled", "net": None, "principal": None}


def sale(net, charges=None, income=None):
    row = {"status": "completed", "net": Fraction(net), "principal": Fraction(100)}
    if charges is not None:
        row["charges"] = Fraction(charges)
    if income is not None:
        row["settled_income"] = Fraction(income)
    return row


class PairedMissingTests(unittest.TestCase):
    def test_eighty_percent_hypothesis_uses_exact_counts_including_unresolved_offers(self):
        for wins, losses, missing, expected in (
            (0, 0, 0, None), (0, 0, 1, "depends_on_missing"),
            (3, 1, 1, "depends_on_missing"), (4, 0, 1, "lower_at_least_80"),
            (3, 2, 1, "upper_below_80"), (4, 1, 0, "lower_at_least_80"),
        ):
            with self.subTest(wins=wins, losses=losses, missing=missing):
                book = PairedOrders(basis="execution")
                lots = [sale(1, 0, 2)] * wins + [sale(0, 1, 0)] * losses + [UNKNOWN] * missing
                for i, row in enumerate(lots):
                    book.add(date(2024, 3, i + 1), [A], [A], {A: row})
                observed = book.report()["overall"]["price"]["observed"]
                self.assertEqual(observed["win_bound_vs_80"], expected)
                if wins >= 3:
                    self.assertEqual(observed["rise_bound_vs_80"], "upper_below_80")
        self.assertIsNone(self.archive(example())["overall"]["base"]["top_1"]["model"]["observed"]
                          ["rise_bound_vs_80"])

    def test_income_can_create_a_win_and_charges_can_erase_a_price_rise(self):
        pair = PairedOrders(basis="execution")
        pair.add(FIRST, [A, C], [C, B], {A: sale("7.401", ".5", 10), B: sale(-1, 2, 0), C: UNKNOWN})
        result = pair.report()["overall"]
        price = result["price"]["observed"]
        self.assertEqual((price["sales"], price["unknown"], price["wins"], price["rises"]), (1, 1, 1, 0))
        self.assertEqual((price["net_cash"], price["pre_fee_cash"], price["charges"], price["settled_income"]),
                         (7.401, 7.901, .5, 10))
        self.assertEqual((price["win_pct"], price["win_bounds_pct"]), (100, [50, 100]))
        self.assertEqual((price["rise_pct"], price["rise_bounds_pct"]), (0, [0, 50]))
        order = result["order"]["observed"]
        self.assertEqual((order["wins"], order["rises"], order["pre_fee_cash"]), (0, 1, 1))
        self.assertEqual(order["mean_net_cash"], -1)
        self.assertIsNone(result["order"]["mean_net_cash"])
        self.assertEqual(result["paired_sales"]["dates"], 0)
        self.assertEqual(result["difference"]["mean_net_cash"], -8.401)
        self.assertEqual(price["unknown_cash_floor"], -7.401)
        self.assertEqual(price["unknown_cash_floor_exact"], "-7401/1000")
        self.assertEqual(order["unknown_cash_floor"], 1)
        sensitivity = result["difference"]["sensitivity"]
        self.assertEqual((sensitivity["shared_unknown"], sensitivity["win_gap_bounds"]), (1, [-1, -1]))
        self.assertEqual(sensitivity["known_cash_gap"], -8.401)
        self.assertIsNone(sensitivity["unknown_cash_floor"])
        self.assertIsNone(sensitivity["unknown_cash_floor_exact"])

    def test_same_ticker_unknown_on_opposite_lists_on_different_dates_never_cancels(self):
        pair = PairedOrders()
        pair.add(FIRST, [A, B, C], [A, D, E], {A: UNKNOWN, B: UNKNOWN, C: sale(7), D: REFUSED, E: sale(-3)})
        first = pair.report()["overall"]
        self.assertEqual(first["difference"]["sensitivity"]["win_gap_bounds"], [-2, -1])
        pair.add(SECOND, [D, E], [B, C], {D: sale(1), E: sale(-2), B: UNKNOWN, C: sale(4)})
        pair.add(LATER, [B], [A], {B: sale(1), A: sale(4)})
        report = pair.report()
        result = report["overall"]
        # A on the first date is shared. The two B outcomes occur on different dates.
        self.assertEqual(result["difference"]["sensitivity"], {
            "shared_unknown": 1, "first_only_unknown": 1, "second_only_unknown": 1,
            "known_win_gap": -1, "win_gap_bounds": [-2, 0], "known_cash_gap": -2,
            "unknown_cash_floor": 2, "unknown_cash_floor_exact": "2",
        })
        self.assertIsNone(result["difference"]["mean_net_cash"])
        self.assertIsNone(result["difference"]["mean_win_pp"])
        price = result["price"]["observed"]
        self.assertEqual((price["sales"], price["unknown"], price["wins"], price["net_cash"]), (4, 2, 3, 7))
        self.assertEqual(price["mean_net_cash"], 1.75)
        self.assertEqual(price["win_pct"], 75)
        self.assertEqual(price["win_bounds_pct"][0], 50)
        self.assertAlmostEqual(price["win_bounds_pct"][1], 500 / 6)
        self.assertEqual(price["profit_factor"], 4.5)
        for key in ("charges", "pre_fee_cash", "settled_income", "rises", "rise_pct", "rise_bounds_pct"):
            self.assertIsNone(price[key])
        order = result["order"]["observed"]
        self.assertEqual((order["sales"], order["unknown"], order["win_bounds_pct"]), (3, 2, [40, 80]))
        self.assertEqual(order["net_cash"], 5)
        self.assertEqual(report["by_signal_year"]["2023"]["difference"]["sensitivity"]["unknown_cash_floor"], 5)
        matched = result["paired_sales"]
        self.assertEqual(matched["dates"], 1)
        self.assertEqual(matched["order"]["observed"], report["by_signal_year"]["2024"]["order"]["observed"])
        self.assertEqual(matched["difference"]["sensitivity"]["known_cash_gap"], 3)
        self.assertIsNone(matched["difference"]["sensitivity"]["unknown_cash_floor"])
        json.dumps(report, allow_nan=False)

    def test_sale_weighting_differs_from_the_frozen_equal_date_mean_and_includes_break_evens(self):
        pair = PairedOrders(basis="execution")
        pair.add(FIRST, [A, B, C], [B, C, A], {A: sale(4, 1, 0), B: sale(-2, 2, 0), C: sale(0, 0, 0)})
        pair.add(LATER, [A], [A], {A: sale(2, 1, 0)})
        report = pair.report()
        for side in ("price", "order"):
            arm = report["overall"][side]
            self.assertAlmostEqual(arm["mean_win_pct"], 200 / 3)
            self.assertEqual(arm["mean_net_cash"], 2)
            observed = arm["observed"]
            self.assertEqual((observed["sales"], observed["wins"], observed["rises"]), (4, 2, 2))
            self.assertEqual((observed["possible_sales"], observed["losses"], observed["break_even"]), (4, 1, 1))
            self.assertEqual((observed["gains"], observed["loss_amount"]), (6, 2))
            self.assertEqual((observed["win_pct"], observed["rise_pct"]), (50, 50))
            self.assertEqual(observed["win_bounds_pct"], [50, 50])
            self.assertEqual(observed["rise_bounds_pct"], [50, 50])
            self.assertEqual((observed["mean_net_cash"], observed["profit_factor"]), (1, 3))
            self.assertEqual((observed["net_cash"], observed["charges"], observed["pre_fee_cash"]), (4, 4, 8))
            self.assertIsNone(observed["unknown_cash_floor"])
            self.assertEqual(observed, report["overall"]["paired_sales"][side]["observed"])
            self.assertEqual(report["by_signal_year"]["2023"][side]["observed"]["profit_factor"], 2)
            self.assertIsNone(report["by_signal_year"]["2024"][side]["observed"]["profit_factor"])

    def test_empty_and_known_no_fills_have_no_rates_or_bounds_but_unknowns_span_the_range(self):
        pair = PairedOrders(basis="execution")
        empty = pair.report()["overall"]["order"]["observed"]
        pair.add(FIRST, [], [], {})
        pair.add(SECOND, [A], [B], {A: UNKNOWN, B: REFUSED})
        result = pair.report()["overall"]
        self.assertEqual(result["order"]["observed"], empty)
        for key in ("sales", "unknown", "wins", "rises", "net_cash", "charges", "pre_fee_cash", "settled_income"):
            self.assertEqual(empty[key], 0)
        for key in ("win_pct", "rise_pct", "win_bounds_pct", "rise_bounds_pct", "mean_net_cash", "profit_factor",
                    "unknown_cash_floor"):
            self.assertIsNone(empty[key])
        unsure = result["price"]["observed"]
        self.assertEqual((unsure["sales"], unsure["unknown"], unsure["unknown_cash_floor"]), (0, 1, 0))
        self.assertIsNone(unsure["win_pct"])
        self.assertIsNone(unsure["rise_pct"])
        self.assertEqual(unsure["win_bounds_pct"], [0, 100])
        self.assertEqual(unsure["rise_bounds_pct"], [0, 100])
        self.assertEqual(result["difference"]["sensitivity"]["win_gap_bounds"], [-1, 0])
        self.assertEqual(result["difference"]["sensitivity"]["unknown_cash_floor"], 0)

    def test_direction_and_known_cash_gap_precede_display_rounding(self):
        pair = PairedOrders(basis="execution")
        tiny = Fraction(1, 10**40)
        pair.add(FIRST, [A, C], [B, D], {A: sale(1, 0, 1), B: sale(1 + tiny, 0, 1), C: REFUSED, D: UNKNOWN})
        result = pair.report()["overall"]
        self.assertEqual(result["price"]["observed"]["rises"], 0)
        self.assertEqual(result["order"]["observed"]["rises"], 1)
        self.assertEqual(result["price"]["observed"]["net_cash"], result["order"]["observed"]["net_cash"])
        sensitivity = result["difference"]["sensitivity"]
        self.assertEqual(sensitivity["known_cash_gap"], float(tiny))
        self.assertEqual(sensitivity["unknown_cash_floor"], -float(tiny))
        self.assertEqual(sensitivity["unknown_cash_floor_exact"], str(-tiny))
        self.assertEqual(sensitivity["win_gap_bounds"], [0, 1])
        self.assertIsNone(result["difference"]["mean_net_cash"])

    def test_cash_floor_is_a_strict_threshold_when_the_display_equals_a_nearby_integer(self):
        pair = PairedOrders(basis="archive")
        shortfall = 1 + Fraction(1, 10**30)
        pair.add(FIRST, [A, B], [B, C], {A: REFUSED, B: sale(-shortfall, 0), C: UNKNOWN})
        result = pair.report()["overall"]
        order = result["order"]["observed"]
        self.assertEqual(order["unknown_cash_floor"], 1)
        floor = Fraction(order["unknown_cash_floor_exact"])
        self.assertEqual(floor, shortfall)
        self.assertEqual(-shortfall + floor, 0)
        self.assertLess(-shortfall + 1, 0)
        self.assertEqual(result["difference"]["sensitivity"]["unknown_cash_floor_exact"], "0")

    def test_basis_validates_exact_charges_and_income_before_advancing_any_period(self):
        for basis in ("unknown", 1, None):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                PairedOrders(basis=basis)
        for basis, invalid in (
                ("net", [sale(1, 0), sale(1, 1, 0)]),
                ("archive", [sale(1), sale(1, -1), sale(1, 0, 1), {**sale(1), "charges": 0.5}]),
                ("execution", [sale(1), sale(1, 0), sale(1, 0, -1), sale(1, -1, 0),
                               {**sale(1, 1), "settled_income": 0.0}, {**UNKNOWN, "charges": Fraction(0)},
                               {**REFUSED, "settled_income": Fraction(0)}])):
            pair = PairedOrders(basis=basis)
            original = pair.report()
            for row in invalid:
                with self.subTest(basis=basis, row=row), self.assertRaises(ValueError):
                    pair.add(FIRST, [A], [A], {A: row})
                self.assertEqual(pair.report(), original)
            pair.add(FIRST, [B], [A], {B: UNKNOWN, A: REFUSED})

    def archive(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ranking.json"
            path.write_text(json.dumps(data), encoding="utf8")
            return review_ranking(path)

    def test_archived_costs_change_net_on_the_same_lots_without_creating_price_or_income_labels(self):
        result = self.archive(example())
        for cost, cash, charges, wins, factor in (("base", 135, 50, 3, 28), ("double", 85, 100, 2, 4.4)):
            three = result["overall"][cost]["top_3"]
            for side in ("model", "control"):
                observed = three[side]["observed"]
                self.assertEqual((observed["sales"], observed["unknown"], observed["wins"]), (5, 0, wins))
                self.assertEqual(observed["win_pct"], 20 * wins)
                self.assertEqual((observed["net_cash"], observed["charges"], observed["pre_fee_cash"]),
                                 (cash, charges, 185))
                self.assertEqual(observed["profit_factor"], factor)
                for key in ("rises", "rise_pct", "rise_bounds_pct", "settled_income"):
                    self.assertIsNone(observed[key])
                self.assertEqual(observed, three["paired_sales"][side]["observed"])
        single = result["overall"]["base"]["top_1"]
        self.assertEqual(single["difference"]["sensitivity"]["known_cash_gap"], -95)
        self.assertEqual(single["difference"]["mean_net_cash"], -47.5)

    def test_archived_pending_and_unresolved_remain_distinct_but_both_widen_win_bounds(self):
        data = example("XTKS")
        unknown(data["rows"][2])
        for row in data["rows"][-2:]:
            unknown(row, "pending")
            row["maturity"] = "2025-02-13"
        base = self.archive(data)["overall"]["base"]
        three = base["top_3"]
        for side in ("model", "control"):
            self.assertEqual((three[side]["pending"], three[side]["unresolved"]), (2, 1))
            observed = three[side]["observed"]
            self.assertEqual((observed["unknown"], observed["sales"], observed["wins"]), (3, 2, 2))
            self.assertEqual(observed["win_bounds_pct"], [40, 100])
            self.assertIsNone(three[side]["mean_net_cash"])
        shared = three["difference"]["sensitivity"]
        self.assertEqual((shared["shared_unknown"], shared["win_gap_bounds"]), (3, [0, 0]))
        self.assertIsNone(shared["unknown_cash_floor"])
        first = base["top_1"]["difference"]["sensitivity"]
        self.assertEqual((first["first_only_unknown"], first["second_only_unknown"]), (2, 1))
        self.assertEqual(first["win_gap_bounds"], [-1, 2])
        self.assertEqual(first["unknown_cash_floor"], -20)
