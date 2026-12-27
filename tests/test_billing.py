"""Reconcile one fictional position over one or two exchange sessions."""

import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.archive import review_archive
from stock_pick_lab.economics import (
    _Portfolio,
    _terms,
    capture_choices,
    compare_strategies,
    evaluate_choices,
    paper_plan,
)
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.levels import research_levels
from stock_pick_lab.snapshot import capture, evaluate
from tests.test_economics import Tape
from tests.test_evidence import fixture


def profile(**rule):
    return {"version": 2, "buy": [], "sell": [],
            "session": [{"name": "clearing", "increment": .01, **rule}]}


def position(**rule):
    tape = Tape()
    tape.cost_bps = 0
    tape.charges = profile(**rule)
    tape.edit(0, volume=100)
    tape.edit(1, low=95)
    return tape


class BillingTests(unittest.TestCase):
    def test_one_combined_rounding_only_when_stopped_on_entry_session(self):
        tape = position(bps=.4)
        saved = tape.capture()
        fill = evaluate_choices(tape, saved)["outcomes"][0]
        self.assertEqual(fill["status"], "completed")
        self.assertEqual(fill["quantity"], 1)
        self.assertEqual(fill["charge_timing"], "same_session")
        # 100.05 * .00004 and 95.952 * .00004 separately round to zero.
        # Combining the two gross values first gives a one-cent invoice.
        self.assertEqual(fill["buy_charges"]["total"], 0)
        self.assertEqual(fill["sell_charges"]["lines"]["clearing"], .01)
        self.assertAlmostEqual(fill["net_pct"], 100 * (95.942 / 100.05 - 1), places=5)
        tape.edit(1, low=99)
        tape.edit(2, low=95)
        later = evaluate_choices(tape, saved)["outcomes"][0]
        self.assertEqual(later["charge_timing"], "separate_sessions")
        self.assertEqual(later["sell_charges"]["total"], 0)
        self.assertLess(fill["net_pct"], later["net_pct"])
        self.assertEqual(tape.capture(), saved)

    def test_combined_invoice_is_per_position_even_when_funded_together(self):
        tape = Tape(names=("A", "B"))
        tape.cost_bps = 0
        tape.charges = profile(fixed=3)
        # Give the two prior return series opposite moves so both pass the correlation gate.
        tape.edit(-3, "XNAS:A", close=101)
        tape.edit(-3, "XNAS:B", close=99)
        for key in ("XNAS:A", "XNAS:B"):
            tape.edit(0, key, volume=100)
            tape.edit(1, key, low=95)
        for factor in (1, 2):
            book = _Portfolio(100000)
            fills = book.step(tape, 199, tape.sessions[200:], tape.rows,
                              _terms(tape, None, 100000, factor), tape.series, None)
            self.assertEqual([f.status for f in fills], ["completed", "completed"])
            for f in fills:
                self.assertEqual(f.buy_charges.total, 3 * factor)
                self.assertEqual(f.sell_charges.total, 0)
            expected = 100000 + 2 * (96 * (1 - .0005 * factor) - 100 * (1 + .0005 * factor) - 3 * factor)
            self.assertAlmostEqual(float(book.cash), expected)

    def test_sizing_uses_buy_only_for_cash_and_larger_of_stop_invoice_totals_for_risk(self):
        tape = position(fixed=100)
        tape.edit(0, volume=50000)
        plan = paper_plan(tape, "XNAS:A")
        self.assertEqual(plan["quantity"], 65)
        self.assertAlmostEqual(plan["reserved"], 65 * 100.5 + 100)
        self.assertAlmostEqual(plan["planned_stop_loss"], 65 * (100.5 - 95.952) + 200)
        self.assertEqual(tape.outcome()["quantity"], 98)
        # A session line can round UP only after combining. For one share the
        # separate stop risk fits 4.55, but the combined risk is 4.558.
        tape = position(bps=.4)
        self.assertEqual(paper_plan(tape, "XNAS:A", capital=1100)["quantity"], 1)
        tape.rows[0].update(close=80, stop=76)
        # Use a cheaper stock so the 10% gross cap permits a one-share position.
        tape.charges = profile(bps=.5)
        self.assertEqual(paper_plan(tape, "XNAS:A", capital=889)["quantity"], 0)
        self.assertEqual(paper_plan(tape, "XNAS:A", capital=890)["quantity"], 1)

    def test_unfilled_blocked_and_time_sale_cannot_receive_a_same_session_discount(self):
        tape = position(fixed=2)
        tape.edit(1, volume=100)
        blocked = tape.outcome()
        self.assertEqual(blocked["status"], "unresolved")
        self.assertEqual(blocked["buy_charges"]["total"], 2)
        self.assertNotIn("sell_charges", blocked)
        self.assertIsNone(blocked["net_pct"])
        tape.edit(1, open=103, high=105)
        self.assertNotIn("buy_charges", tape.outcome())
        tape.edit(1, open=100, low=99)
        held = tape.outcome()
        self.assertEqual(held["reason"], "time")
        self.assertEqual(held["sell_charges"]["total"], 2)

    def test_chart_and_move_assumptions_separate_sale_sessions_without_changing_size(self):
        tape = position(fixed=1)
        tape.rows[0]["volume"] = 100
        plan = paper_plan(tape, "XNAS:A", gross_move_pct=1.6)
        levels = research_levels(tape, tape.rows[0], 199, gross_move_pct=1.6)
        scenarios = levels["scenarios"]
        for comparison in (plan["cost_sensitivity"], scenarios["custom"]):
            self.assertFalse(comparison["normal"]["positive_after_costs"])
            self.assertTrue(comparison["same_session"]["normal"]["positive_after_costs"])
            self.assertEqual(comparison["same_session"]["doubled_same_quantity"]["sell_charges"]["total"], 0)
        for name in ("normal", "doubled"):
            self.assertEqual(scenarios[name]["quantity"], scenarios["same_session"][name]["quantity"])
            self.assertEqual(scenarios["same_session"][name]["bear"]["sell_charges"], 0)
            self.assertIsNone(scenarios["same_session"][name]["illiquid_exit"]["net_pnl"])

    def test_local_units_and_lots_survive_snapshot_and_archive_round_trip(self):
        for region in [("XNAS", "America/New_York", "USD", 1, 1), ("NSE", "Asia/Kolkata", "INR", 1, 1),
                       ("XLON", "Europe/London", "GBP", .01, 10), ("XTKS", "Asia/Tokyo", "JPY", 1, 100)]:
            with self.subTest(exchange=region[0]), TemporaryDirectory() as temp:
                data = fixture(*region)
                del data["cost_bps"]
                data["charges"] = profile(fixed=1)
                data["bars"][400].update(low=100, volume=900000)
                view = Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None)
                market = view.market()
                saved = Path(temp) / "signal.json"
                capture(market.at(199).market(), saved, economic=True, capital=300000)
                report = evaluate(market, saved)
                fill, = report["outcomes"]
                self.assertEqual(fill["reason"], "stop")
                self.assertEqual(fill["sell_charges"]["total"], 0)
                self.assertGreater(fill["quantity"], 0)
                self.assertEqual(fill["quantity"] % region[-1], 0)
                self.assertAlmostEqual(fill["net_pct"], 100 * (fill["exit"] * fill["quantity"] * region[3]
                                       / (fill["entry"] * fill["quantity"] * region[3] + 1) - 1), places=5)
                archive = review_archive(market, [saved])
                self.assertEqual(archive["normal"]["picks"]["completed"], 1)
                self.assertEqual(archive["doubled"]["picks"]["completed"], 1)
                json.dumps(archive, allow_nan=False)

    def test_direct_choices_reject_another_evaluator_before_reading_outcomes(self):
        tape = Tape()
        saved = tape.capture()
        altered = deepcopy(saved)
        altered["implementation"]["sha256"] = "aa" * 32
        old = deepcopy(saved)
        del old["implementation"]
        for original in (altered, old):
            with self.assertRaisesRegex(ValueError, "original release"):
                evaluate_choices(tape, original)

    def test_callers_decimal_settings_cannot_change_a_reservation_or_result(self):
        data = fixture(count=210)
        m = Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()
        plan = paper_plan(m, "XNAS:007.A", capital=99743.11)
        self.assertEqual(plan["quantity"], 81)
        captured = capture_choices(m, index=204)
        expected = evaluate_choices(m, captured)
        backtest = compare_strategies(m)
        with localcontext(prec=6, rounding=ROUND_DOWN) as options:
            self.assertEqual(plan, paper_plan(m, "XNAS:007.A", capital=99743.11))
            self.assertEqual(captured, capture_choices(m, index=204))
            self.assertEqual(expected, evaluate_choices(m, captured))
            self.assertEqual(backtest, compare_strategies(m))
            self.assertEqual(options.prec, 6)
            self.assertEqual(options.rounding, ROUND_DOWN)
            self.assertEqual(Decimal(1) / 7, Decimal(".142857"))
