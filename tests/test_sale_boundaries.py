"""A rejected opening cannot remove a disputed exit from a cost comparison."""

import unittest
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab import economics, horizon_replay
from stock_pick_lab.funded_matches import check_offer
from stock_pick_lab.horizon_account_metrics import _book_sales, sales_summary
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.peer_learning import PeerWalk
from stock_pick_lab.peer_metrics import _disposition
from stock_pick_lab.quantity_fits import _Builder
from stock_pick_lab.sale_integrity import check_receipt
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_funded_matches import candidate
from tests.test_horizon_account_metrics import sale
from tests.test_horizon_funding import compare, market, offer
from tests.test_horizon_sale import action, bar, history, run_sale
from tests.test_horizon_walk import FORECAST, VIEW
from tests.test_peer_learning import features
from tests.test_sale_integrity import _funded
from tests.test_training_identity import cohort


class DispositionTests(unittest.TestCase):
    def test_only_an_opening_refusal_can_remove_a_prediction_under_stress(self):
        day = date(2022, 1, 1)
        end = day + timedelta(days=15)
        walk = WalkForward()
        walk.begin(day)
        forecast = walk.project(.55, .55, FORECAST)
        for reason in ("missing_session", "target_retry_not_yet_known", "exit_capacity_or_limit",
                       "interrupted_holding", "stop", "target_retry", "time", "  Target ", "entry",
                       "partial_exit", "open", None, 1, []):
            result = {"status": "unfilled", "reason": reason, "quantity": 0}
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                walk.record(forecast, end, dict(VIEW, doubled=result))
        self.assertEqual(walk.report()["mature_forecasts"], {})
        walk.record(forecast, end, dict(VIEW, doubled={"status": "unfilled", "reason": "slipped_gap"}))
        walk.begin(end + timedelta(days=1))
        self.assertEqual(walk.fit.sales, 1)

    def test_incomplete_receipts_have_the_same_rules_in_summary_and_paired_grades(self):
        for row in (
            {"status": "skipped", "reason": "time"},
            {"status": "skipped", "reason": "interrupted_holding"},
            {"status": "unresolved", "reason": "target"},
            {"status": "unfilled", "reason": "open_gap", "held_quantity": 1},
            {"status": "unfilled", "reason": "open_gap", "retry_days": ["2025-03-03"]},
            {"status": "unfilled", "reason": "open_gap", "target_trigger_day": "2025-03-02"},
            {"status": "unfilled", "reason": "open_gap", "reasons": ["exit_capacity_or_limit"]},
            {"status": "unfilled", "reason": "open_gap", "adjustments": [{"shares_before": 10}]},
            {"status": "unfilled", "reason": "entry_capacity", "entry": 100},
            {"status": "unfilled", "reason": "entry_capacity", "quantity": False},
            {"status": "unfilled", "reason": "target_retry_not_yet_known"},
        ):
            with self.subTest(record=row, comparison="paired"), self.assertRaises(ValueError):
                _disposition(row)
            with self.subTest(record=row, comparison="summary"), self.assertRaises(ValueError):
                summarize([(FORECAST, row, None)])

    def test_a_real_blocked_exit_preserves_both_prediction_bounds(self):
        data = history()
        bar(data, 2, low=95, volume=1)
        for multiple in (1, 2):
            result = run_sale(data, multiple=multiple)
            self.assertEqual(_disposition(result), ("unresolved", None))
            totals = summarize([(FORECAST, result, None)])
            for name in ("sale_rise_forecast", "profit_forecast"):
                self.assertEqual(totals[name]["accuracy_bounds_pct"], [0., 100.])
                self.assertEqual(totals[name]["unresolved_predictions"], 1)
            with self.assertRaises(ValueError):
                _disposition(dict(result, status="unfilled", reason="entry_capacity"))

    def test_outstanding_sale_reasons_cannot_reduce_the_denominator(self):
        for reason in ("unknown", "exit_blocked", "partial_exit", "open"):
            pending = {"status": "unresolved", "reason": reason}
            self.assertEqual(_disposition(pending), ("unresolved", None))
            for status in ("skipped", "unfilled"):
                with self.subTest(reason=reason, status=status), self.assertRaises(ValueError):
                    _disposition(dict(pending, status=status))
            result = summarize([(FORECAST, VIEW["normal"], None), (FORECAST, pending, None)])
            self.assertEqual(result["profit_forecast"]["accuracy_bounds_pct"], [0., 50.])
            self.assertEqual(result["sale_rise_forecast"]["accuracy_bounds_pct"], [50., 100.])

    def test_substituted_opening_refusal_needs_evidence_before_an_ordinary_label_is_released(self):
        data = history()
        audit, record, _, days = cohort(data)
        simulate = horizon_replay.replay_sale
        different = history()
        bar(different, 1, open=101)
        wrong = run_sale(different, multiple=2)
        self.assertEqual((wrong["status"], wrong["reason"]), ("unfilled", "open_gap"))

        def substitute(*args, **kwargs):
            return wrong if args[4].multiple == 2 else simulate(*args, **kwargs)

        with patch.object(horizon_replay, "replay_sale", substitute), self.assertRaises(ValueError):
            record()
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 0)

    def test_verified_stress_only_refusal_preserves_the_ordinary_sale(self):
        data = history(90)
        bar(data, 1, open=100.43)
        audit, record, _, days = cohort(data, recovery=True)
        record()
        pair = audit.details[0]["original"]
        self.assertEqual(pair["normal"]["status"], "completed")
        self.assertEqual(pair["doubled"]["reason"], "slipped_gap")
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 1)
        self.assertEqual(audit.recovery.walk.fit.sales, 1)

    def test_an_unfilled_account_event_cannot_reclassify_an_outstanding_sale(self):
        key = "2025-01-04", "XTKS:0020", "ISSUER"
        book = SimpleNamespace(sales=[], trail={key: ("unfilled", "entry_capacity", 1)})
        self.assertEqual(_book_sales(book), {})
        for state in ("skipped", "unfilled"):
            for reason in ("target", "interrupted_holding", "exit_capacity_or_limit", "pending", "entry"):
                book.trail[key] = (state, reason, 1)
                with self.subTest(state=state, reason=reason), self.assertRaises(ValueError):
                    _book_sales(book)

    def test_funded_opening_cannot_consume_a_disputed_sale_as_a_refusal(self):
        view = market(fixture(count=270))
        disputed = {"status": "unfilled", "reason": "exit_capacity_or_limit"}
        with patch.object(HorizonPosition, "advance", return_value=disputed), self.assertRaises(ValueError):
            compare(view, {252: [offer(view, 252)]})

    def test_failed_comparison_cannot_change_peer_training(self):
        day = date(2022, 1, 1)
        end = day + timedelta(days=15)
        broken = {"status": "unfilled", "reason": "interrupted_holding"}
        peers = PeerWalk()
        peers.begin(day)
        decision = peers.project(FORECAST, features())
        with self.assertRaises(ValueError):
            peers.record(decision, end, dict(VIEW, doubled=broken))
        peers.record(decision, end, VIEW)
        peers.begin(end + timedelta(days=1))
        self.assertEqual(peers.report()["market"]["training_sales"], 1)

    def test_disputed_sale_cannot_partly_record_an_annual_batch(self):
        day = date(2022, 1, 1)
        end = day + timedelta(days=15)
        broken = {"status": "unfilled", "reason": "interrupted_holding"}
        pool = _Builder("swing")
        rows = [({"ticker": "XLON:R", "issuer": "R"}, VIEW["normal"], None, Fraction(102, 100)),
                ({"ticker": "XLON:S", "issuer": "S"}, broken, None, None)]
        with self.assertRaises(ValueError):
            pool.record(day, end, rows, None)
        self.assertIsNone(pool.through)
        self.assertEqual(pool.states.total(), 0)


class FixedSaleTests(unittest.TestCase):
    def test_booked_fixed_stop_or_target_must_fit_its_cash_result(self):
        for reason, cash in (("stop", "4"), ("stop", "-.5"), ("target", "-32")):
            row = dict(sale(1, cash, reason=reason), exit_quantity=10)
            with self.subTest(reason=reason, cash=cash), self.assertRaises(ValueError):
                sales_summary([row])
        for reason in ("target_retry", "issuer_notice_exit", "time"):
            for cash in ("4", "-32"):
                row = dict(sale(1, cash, reason=reason), exit_quantity=10)
                self.assertEqual(sales_summary([row])["completed"], 1)
        flat = dict(sale(1, "-10", reason="stop"), exit_quantity=10, exit=100.)
        with self.assertRaises(ValueError):
            sales_summary([flat])

    def test_five_session_fixed_stop_cannot_be_a_profitable_timeout(self):
        tape = Tape()
        tape.edit(5, close=102)
        plan = tape.capture()["choices"][0]
        result = economics._fill(tape, plan, tape.sessions[199], tape.sessions[200:],
                                 economics._terms(tape, None, 100000))
        self.assertGreater(result.profit, 0)
        with self.assertRaises(ValueError):
            replace(result, _receipt=None, reason="stop").report()

    def test_earliest_scheduled_exit_is_the_fifteenth_session(self):
        sale_record = run_sale(history())
        early = date.fromisoformat(sale_record["entry_day"]) + timedelta(days=13)
        sale_record["day"] = sale_record["attempts"][-1]["date"] = str(early)
        with self.assertRaises(ValueError):
            check_receipt(sale_record)

    def test_short_horizon_timeout_cannot_replace_a_later_scheduled_exit(self):
        view = market(fixture(count=350))
        row = candidate(view, 252, length=15)
        self.assertEqual(row["isolated"]["normal"]["reason"], "time")
        check_offer(row, view.sessions[253:268])
        with self.assertRaises(ValueError):
            check_offer(row, view.sessions[253:343])

    def test_opening_session_has_no_post_purchase_share_change(self):
        row = dict(sale(1, "-32", reason="stop"), exit_quantity=20, exit=48.425)
        self.assertEqual(sales_summary([row])["completed"], 1)
        with self.assertRaises(ValueError):
            sales_summary([dict(row, day=row["entry_day"])])

    def test_dividend_and_slippage_can_reduce_the_displayed_target_price(self):
        data = history()
        pay = data["sessions"][201]
        action(data, 2, kind="dividend", amount=10, pay_date=pay["date"], settled_at=pay["close"])
        bar(data, 2, open=90, low=89, high=98, close=97)
        lot, result, _ = _funded(data)
        self.assertEqual(result["reason"], "target")
        self.assertFalse(result["sale_rise"])
        self.assertEqual(sales_summary([lot.sale(result)])["wins"], 1)
        data = history()
        bar(data, 1, low=100, high=101)
        # The raw target clears the slipped purchase, the slipped sale does not.
        for multiple in (1, 2):
            stop = Fraction(100) - Fraction(3 * multiple, 100)
            lot, result, _ = _funded(data, multiple=multiple, levels=(stop, 300 - 2 * stop))
            self.assertEqual(result["reason"], "target")
            self.assertFalse(result["sale_rise"])
            self.assertEqual(sales_summary([lot.sale(result)])["losses"], 1)
