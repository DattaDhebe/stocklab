"""Reference-only shortlist reviews on fictional closing data."""

import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import write_forecast_demo
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.quantity_picks import prepare_indexes
from tests import test_history
from tests.test_evidence import fixture
from tests.test_levels import market_for
from tests.test_snapshot_diagnostics import population


def _one_share(data):
    for bar in data["bars"]:
        if bar["ticker"] == "XNAS:007.A":
            bar["volume"] = 100


def _names(report):
    return [row["ticker"] for row in report["matches"]]


class PickAffordabilityTests(unittest.TestCase):
    def test_contested_original_order_budget_and_no_reservation(self):
        data = population(5)
        data["listings"][0]["lot_size"] = 100
        market = market_for(data)
        original = pick_stocks(market, limit=2)
        self.assertEqual(original, pick_stocks(market, limit=2, affordable_first=False))
        self.assertNotIn("affordability", original)
        self.assertNotIn("affordable_first", original["filters"])
        self.assertEqual(_names(original), ["XNAS:007.A", "XNAS:F1"])
        with patch("stock_pick_lab.economics._fill", side_effect=AssertionError("No simulated fill")):
            report = pick_stocks(market, limit=2, affordable_first=True)
        self.assertEqual(_names(report), ["XNAS:F1", "XNAS:F2"])
        self.assertTrue(report["filters"]["affordable_first"])
        self.assertEqual((report["universe"], report["matched"]), (5, 5))
        audit = report["affordability"]
        self.assertTrue(audit["contested"])
        self.assertFalse(audit["shared_capital"] or audit["trading_authority"])
        self.assertEqual((audit["reviewed"], audit["eligible"], audit["feasible"], audit["selected"]),
                         (5, 5, 4, 2))
        self.assertEqual(audit["reasons"], {"size_below_lot": 1, "reference_feasible": 2, "slot_limit": 2})
        reviews = audit["reviews"]
        self.assertEqual([r["original_rank"] for r in reviews], [1, 2, 3, 4, 5])
        self.assertEqual([r["slot"] for r in reviews], [None, 1, 2, None, None])
        self.assertEqual([r["shown"] for r in reviews], [False, True, True, False, False])
        self.assertEqual((reviews[0]["status"], reviews[0]["quantity"]), ("NO_TRADE", 0))
        self.assertEqual([r["quantity"] for r in reviews[1:]], [82] * 4)
        for i, match in enumerate(report["matches"], 1):
            self.assertEqual(match["affordability"], reviews[i])
            levels = match["current"]["levels"]
            self.assertEqual(reviews[i]["net_at_target"], levels["scenarios"]["normal"]["bull"]["net_pnl"])
            for key in ("quantity", "target", "entry_reference"):
                self.assertEqual(reviews[i][key], levels[key])
        self.assertEqual(pick_stocks(market, limit=2), original)
        json.dumps(report, allow_nan=False)

    def test_one_share_is_insufficient_at_or_below_fee_boundary(self):
        data = population(2)
        _one_share(data)
        del data["cost_bps"]
        # One share from 120.4 to 122.8, with 5 bps slippage each way.
        for fixed, feasible in ((2.27839999, True), (2.2784, False), (2.27840001, False)):
            data["charges"] = {"version": 1, "buy": [], "sell": [
                {"name": "ticket", "increment": 1e-8, "fixed": fixed}]}
            with self.subTest(fixed=fixed):
                report = pick_stocks(market_for(data), limit=1, affordable_first=True, gross_move_pct=100)
                first = report["affordability"]["reviews"][0]
                self.assertEqual(first["quantity"], 1)
                self.assertEqual(first["feasible"], feasible)
                self.assertEqual(first["reason"], "reference_feasible" if feasible else "nonpositive_at_target")
                self.assertAlmostEqual(first["net_at_target"], 2.2784 - fixed, places=10)
                self.assertEqual(_names(report), ["XNAS:007.A" if feasible else "XNAS:F1"])

    def test_both_session_timings_must_clear_costs(self):
        data = population(2)
        _one_share(data)
        del data["cost_bps"]
        # Joint turnover rounds to a single fee of 3, each separate charge to zero.
        data["charges"] = {"version": 2, "buy": [], "sell": [], "session": [
            {"name": "combined", "bps": 100, "increment": 3}]}
        market = market_for(data)
        levels = pick_stocks(market, limit=1)["matches"][0]["current"]["levels"]
        self.assertTrue(levels["scenarios"]["normal"]["bull"]["positive_after_costs"])
        self.assertFalse(levels["scenarios"]["same_session"]["normal"]["bull"]["positive_after_costs"])
        result = pick_stocks(market, limit=1, affordable_first=True)
        first = result["affordability"]["reviews"][0]
        self.assertEqual(first["reason"], "nonpositive_at_target")
        self.assertAlmostEqual(first["net_at_target"], -.7216)

    def test_no_competition_or_no_feasible_names_preserves_diagnostics(self):
        data = population(3)
        data["listings"][0]["lot_size"] = 100
        market = market_for(data)
        review = pick_stocks(market, limit=3, affordable_first=True)
        self.assertEqual(_names(review), _names(pick_stocks(market)))
        self.assertFalse(review["affordability"]["contested"])
        self.assertEqual(review["affordability"]["selected"], 2)
        self.assertIsNone(review["matches"][0]["affordability"]["slot"])
        del data["cost_bps"]
        market = market_for(data)
        review = pick_stocks(market, limit=1, affordable_first=True)
        self.assertEqual(_names(review), ["XNAS:007.A"])
        self.assertTrue(review["affordability"]["contested"])
        self.assertEqual(review["affordability"]["selected"], 0)
        self.assertEqual(review["affordability"]["reasons"], {"costs_unknown": 3})
        self.assertIsNone(review["matches"][0]["affordability"]["quantity"])
        self.assertEqual(_names(pick_stocks(market, limit=1, affordable_first=True, cost_bps=17)), ["XNAS:F1"])

    def test_quote_units_volume_cap_and_ineligible_match(self):
        for venue, expected in ((("XLON", "Europe/London", "GBP", .01, 100), 3000),
                                (("XTKS", "Asia/Tokyo", "JPY", 1, 100), 0)):
            market = market_for(fixture(*venue))
            report = pick_stocks(market, affordable_first=True)
            review = report["matches"][0]["affordability"]
            self.assertEqual(review["quantity"], expected)
            self.assertEqual(review["feasible"], expected > 0)
        data = fixture()
        data["listings"][0]["eligible"] = False
        market = market_for(data)
        result = pick_stocks(market, ticker="XNAS:007.A", affordable_first=True)
        row, = result["matches"]
        self.assertEqual(row["affordability"]["reason"], "screen_rejected")
        self.assertEqual(row["affordability"]["status"], "NO_TRADE")
        self.assertIsNone(row["current"]["levels"])
        self.assertEqual(result["affordability"]["eligible"], 0)
        self.assertEqual(pick_stocks(market, affordable_first=True)["affordability"]["reviews"], [])

    def test_review_limit_does_not_truncate_selection_or_totals(self):
        data = population(51)
        for row in data["listings"]:
            if row["ticker"] != "XNAS:F9":
                row["lot_size"] = 100
        report = pick_stocks(market_for(data), limit=2, affordable_first=True)
        self.assertEqual(_names(report), ["XNAS:F9"])
        self.assertEqual(report["matches"][0]["affordability"]["original_rank"], 51)
        audit = report["affordability"]
        self.assertEqual((audit["reviewed"], len(audit["reviews"]), audit["reviews_omitted"]), (51, 50, 1))
        self.assertEqual(audit["reasons"], {"size_below_lot": 50, "reference_feasible": 1})

    def test_original_receipt_call_and_exclusion_are_unchanged(self):
        case = test_history.HistoryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.reserve(253, .7)
        market = case.view(253)
        history = load_forecast_history(market, case.book, case.study)
        before = history.at(market, 253)
        original = pick_stocks(market, history=history, call_filter="called")
        review = pick_stocks(market, history=history, call_filter="called", affordable_first=True, capital=1)
        self.assertEqual(_names(review), _names(original))
        self.assertTrue(review["matches"])
        self.assertEqual(review["affordability"]["selected"], 0)
        self.assertEqual(review["matches"][0]["current"]["forecast"], original["matches"][0]["current"]["forecast"])
        self.assertEqual(history.at(market, 253), before)

    def test_quantity_cannot_exceed_the_independent_size_or_disregard_lot(self):
        with TemporaryDirectory() as root:
            info = write_forecast_demo(Path(root) / "book", "japan", replay=True)
            market = load_evidence(Path(info["evidence"]), date.fromisoformat(info["last_signal"])).market(
                selector="full")
            history = load_forecast_history(market, Path(info["book"]), info["study_id"])
        _, index = prepare_indexes(market, history, False, True, False)
        for size, reason in ((1, "invalid_lot"), (100, "reference_feasible"), (10**9, "size_limit")):
            report = pick_stocks(market, history=history, horizon="swing", order_size=size, basis="technical",
                                 _quantity_index=index, affordable_first=True, capital=100_000_000)
            thin, liquid = report["matches"]
            self.assertEqual(thin["affordability"]["reason"], "size_below_lot")
            self.assertIsNone(thin["affordability"]["slot"])
            review = liquid["affordability"]
            order = liquid["order_analysis"]["current"]["normal"]
            self.assertEqual(review["max_independent_quantity"], order["max_independent_quantity"])
            self.assertEqual(review["reason"], reason)
            self.assertEqual(review["feasible"], order["within_independent_limits"])
            if size == 100:
                self.assertEqual((review["slot"], liquid["current"]["forecast"]["model_rank"]), (1, 2))
                target, entry = review["target"], review["entry_reference"]
                self.assertAlmostEqual(review["net_at_target"],
                                       size * (target * .9995 * .9992 - entry * 1.0005 * 1.0008))
            else:
                self.assertIsNone(review["slot"])

    def test_late_volume_receipt_cannot_change_the_original_choice(self):
        data = population(2)
        before = pick_stocks(market_for(data), limit=1, affordable_first=True)
        last = data["sessions"][-1]
        cutoff = datetime.fromisoformat(last["decision"])
        bar = next(b for b in data["bars"] if b["date"] == last["date"] and b["ticker"] == "XNAS:007.A")
        correction = dict(bar, volume=1, revision=1, received_at=(cutoff + timedelta(microseconds=1)).isoformat())
        data["bars"].append(correction)
        later = pick_stocks(market_for(data), limit=1, affordable_first=True)
        self.assertEqual(later["affordability"], before["affordability"])
        correction["received_at"] = cutoff.isoformat()
        revised = pick_stocks(market_for(data), limit=1, affordable_first=True)
        self.assertEqual(_names(revised), ["XNAS:F1"])
        self.assertEqual(revised["affordability"]["reasons"]["size_below_lot"], 1)
        explicit = pick_stocks(market_for(data), ticker="XNAS:F1", basis="reports", affordable_first=True)
        self.assertEqual(explicit["matches"][0]["affordability"]["reason"], "not_rise")

    def test_boolean_only(self):
        market = market_for(fixture())
        for value in (None, 0, "false"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pick_stocks(market, affordable_first=value)
