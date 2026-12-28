"""Same market, same scheduled decision, two rankings of net gains."""

import json
import unittest
from contextlib import redirect_stderr
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from unittest.mock import patch

from tests import test_horizon_replay
from tests.test_horizon_sale import bar, history, inputs


class PairedReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(cls.case.doCleanups)
        cls.case.setUp()
        cls.case.create("slot-replay")
        cls.args = ("--paired-orders", "--release-before", "2025-12-25")

    def test_explicit_boundary_and_no_implicit_order_fit(self):
        with redirect_stderr(StringIO()), self.assertRaisesRegex(ValueError, "release-before"):
            self.case.replay("--paired-orders")
        with patch("stock_pick_lab.quantity_fits.build_pools", side_effect=AssertionError("unexpected pool")):
            self.assertNotIn("paired_orders", self.case.replay("--release-before", self.args[-1]))

    def test_short_history_withholds_the_pair_instead_of_sorting_unknowns_last(self):
        ordinary = self.case.replay("--release-before", self.args[-1])
        result = self.case.replay(*self.args)
        self.assertNotEqual(result["evidence_id"], ordinary["evidence_id"])
        review = result["paired_orders"]
        self.assertFalse(any(review[k] for k in ("automatic_promotion", "verified_accuracy",
                                                "verified_forward", "trading_authority")))
        for name in ("swing", "positional"):
            self.assertEqual(result[name], ordinary[name])
            self.assertEqual(review[name]["status"], "insufficient_evidence")
        earlier = review["swing"]["released"]
        self.assertGreater(earlier["mature_dates"], 0)
        self.assertEqual(earlier["unscored_dates"], earlier["mature_dates"])
        self.assertFalse(earlier["complete_schedule"])
        self.assertEqual(earlier["normal"]["top_3"]["overall"]["return_uncertainty"]["reason"],
                         "incomplete_window")
        self.assertIsNone(earlier["normal"]["top_3"]["overall"]["difference"]["mean_net_cash"])
        json.dumps(review, allow_nan=False)

    def test_before_opening_neither_limit_nor_boundary_change_selection(self):
        full = self.case.replay(*self.args)
        before = full["swing"]["details"][0]["end_date"]
        earlier = self.case.replay("--paired-orders", "--release-before", before)["paired_orders"]
        later = full["paired_orders"]
        self.assertNotEqual(earlier["review_id"], later["review_id"])
        self.assertEqual(earlier["selection_id"], later["selection_id"])
        self.assertGreater(earlier["swing"]["withheld_dates"], 0)
        self.assertEqual(earlier["swing"]["released"]["mature_dates"], 0)
        hidden = self.case.replay(*self.args, "--detail-limit", "0")
        self.assertEqual(hidden["evidence_id"], full["evidence_id"])
        self.assertEqual(hidden["paired_orders"]["swing"]["details"], [])
        self.assertEqual(hidden["paired_orders"]["swing"]["released"], later["swing"]["released"])

    def test_exact_order_scores_precede_list_cutoff_and_ignore_input_order(self):
        from stock_pick_lab.paired_replay import _rank
        score = Decimal("0.7")
        names = {f"XNAS:{c}": Fraction(score) for c in "DCBA"}
        names["XNAS:D"] += Fraction(1, 10**200)
        self.assertEqual(_rank(names), ["XNAS:D", "XNAS:A", "XNAS:B"])
        self.assertEqual(_rank(names), _rank(dict(reversed(names.items()))))
        self.assertEqual(_rank({}), [])


def settled(data, multiple=1):
    from stock_pick_lab.economics import _size
    from stock_pick_lab.paired_replay import _sale
    view, row, day, period, terms, capital, levels = inputs(data, multiple=multiple)
    row["levels"] = levels
    plan = _size(view, row, day, terms, Decimal(capital) / 10, Decimal(capital) / 200)
    return _sale(view, row, day, period, terms, plan, False)


class SettlementTests(unittest.TestCase):
    def test_missing_opening_is_unknown_but_observed_refusal_is_a_no_fill(self):
        data = history()
        bar(data, 1, open=115, high=116)
        sale, reason = settled(data)
        self.assertEqual((sale["status"], reason), ("unfilled", "open_gap"))
        del data["bars"][400]
        sale, reason = settled(data)
        self.assertEqual((sale["status"], reason), ("unresolved", "interrupted_before_entry"))
        self.assertIsNone(sale["principal"])
        self.assertIsNone(sale["net"])

    def test_unobserved_close_after_target_does_not_erase_the_sale(self):
        data = history()
        del data["bars"][416]
        self.assertEqual(settled(data)[0]["status"], "unresolved")
        bar(data, 2, high=109)
        sale, reason = settled(data)
        self.assertEqual((sale["status"], reason), ("completed", "target"))
        self.assertEqual(sale["principal"], 9 * Fraction("100.05"))
        self.assertGreater(sale["net"], settled(data, multiple=2)[0]["net"])

    def test_zero_stressed_quantity_cannot_be_replaced_after_seeing_the_open(self):
        from stock_pick_lab.paired_replay import _sale
        with patch("stock_pick_lab.paired_replay.coverage", side_effect=AssertionError("read outcomes")):
            sale, reason = _sale(None, None, None, None, None, {"quantity": 0, "reason": "size_below_lot"}, False)
        self.assertEqual((sale["status"], reason), ("unfilled", "size_below_lot"))


class PairedDashboardTests(unittest.TestCase):
    def test_real_annual_pool_does_not_enable_an_unrequested_portfolio_filter(self):
        c = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.create("paired-replay")
        original = {p: p.read_bytes() for p in c.book.iterdir()}
        path = c.root / "orders.html"
        args = ("--funded-horizons", "--order-review", "--release-before", c.demo["release_before"])
        result = c.replay(*args, "--paired-orders", "--order-dashboard", str(path))
        paired = result["paired_orders"]
        self.assertNotIn("quantity_model", result)
        self.assertEqual(result["funded"], c.replay(*args)["funded"])
        self.assertIn('class="paired-orders"', path.read_text(encoding="utf8"))
        self.assertEqual({p: p.read_bytes() for p in c.book.iterdir()}, original)
        swing = paired["swing"]
        self.assertEqual((swing["recorded_dates"], swing["withheld_dates"]), (8, 3))
        year = paired["pools"]["swing"]["by_signal_year"]["2025"]
        self.assertTrue(year["supported"])
        self.assertLess(year["through"], "2025-01-01")
        self.assertTrue(any(d["price"] != d["order"] for d in swing["details"] if d["period"] != "withheld"))
        self.assertEqual(swing["details"][-1]["signal_date"], c.demo["last_signal"])
        for key, n in (("released", 2), ("later", 3)):
            window = swing[key]
            self.assertTrue(window["complete_schedule"])
            for cost in ("normal", "doubled"):
                self.assertEqual(window[cost]["benchmark_dates"], n)
                for depth in (1, 3):
                    stats = window[cost][f"top_{depth}"]["overall"]
                    self.assertEqual(stats["dates"], n)
                    self.assertEqual(stats["order"]["selected_places"], stats["price"]["selected_places"])
                    self.assertEqual(stats["paired_sales"]["dates"], stats["both_complete"])
                    for arm in ("price", "order"):
                        sales = [d["listings"][k][cost] for d in swing["details"] if d["period"] == key
                                 for k in d[arm][:depth]]
                        self.assertEqual(len(sales), stats[arm]["selected_places"])
                        if all(sale["status"] != "unresolved" for sale in sales):
                            self.assertAlmostEqual(sum(sale["net_cash"] or 0 for sale in sales) / n,
                                                   stats[arm]["mean_net_cash"])
        for day in swing["details"]:
            for name in ("price", "order"):
                exact = {k: Fraction(row[name + "_exact"]) for k, row in day["listings"].items()}
                self.assertEqual(day[name], sorted(sorted(exact), key=exact.get, reverse=True)[:3])
            if day["period"] == "withheld":
                self.assertTrue(all("normal" not in row for row in day["listings"].values()))
