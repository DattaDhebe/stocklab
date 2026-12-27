"""A proposed purchase, a blocked exit and a realized sale are different observations."""

import unittest
from copy import deepcopy
from datetime import date, timedelta

from stock_pick_lab.horizon_account_metrics import sales_summary
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.sale_integrity import check_receipt
from tests.test_horizon_account_metrics import sale as booked
from tests.test_horizon_metrics import estimate_pair, sale
from tests.test_horizon_sale import action, bar, history, run_sale
from tests.test_horizon_walk import FORECAST, VIEW


def _summary(row, forecast=None):
    return summarize([(forecast or estimate_pair(), row, 0.0)])


class SaleStateTests(unittest.TestCase):
    def test_no_comparison_credits_a_conflicting_reservation_or_partial(self):
        for conflict in ({"state": "reserved"}, {"unfilled": True}, {"partial": True},
                         {"approved": True}, {"reservation": "conditional_open"}, {"filled": False},
                         {"blocked_by": "volume"}, {"status": "unfilled"}, {"reason": "entry_capacity"}):
            with self.subTest(conflict=conflict):
                with self.assertRaises(ValueError):
                    _summary(dict(sale(), **conflict))
                with self.assertRaises(ValueError):
                    sales_summary([dict(booked(0, "10"), **conflict)])
        self.assertEqual(sales_summary([booked(0, "10")])["wins"], 1)
        self.assertEqual(_summary(sale())["wins"], 1)

    def test_future_fit_cannot_absorb_a_refused_order_with_copied_returns(self):
        walk = WalkForward()
        day = date(2022, 1, 1)
        walk.begin(day)
        decision = walk.project(.55, .55, FORECAST)
        for conflict in ({"order_status": "unfilled"}, {"win": False}, {"net_return": -.01},
                         {"gross_return": -.01}, {"win": 1}):
            normal = dict(VIEW["normal"], **conflict)
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                walk.record(decision, day + timedelta(days=15), dict(VIEW, normal=normal))
        walk.begin(day + timedelta(days=16))
        self.assertEqual(walk.fit.sales, 0)

    def test_compact_price_direction_and_explicit_offer_identity_must_match(self):
        identity = {"ticker": "XNAS:007", "issuer": "CITY", "rank": 1, "signal_date": "2025-02-03"}
        proposal = dict(estimate_pair(), **identity)
        row = dict(sale(), **identity, gross_return=.1)
        self.assertEqual(_summary(row, proposal)["wins"], 1)
        for changed in ({"gross_return": -.01}, {"gross_return": 0}, {"gross_return": True},
                        {"ticker": "XNAS:7"}, {"issuer": "ALTERNATE"}, {"rank": True},
                        {"signal_date": "2025-02-04"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                _summary(dict(row, **changed), proposal)
        # Net gains can include a settled dividend independent of price direction.
        gain = _summary(dict(sale(1, .01, False), gross_return=-.01))
        self.assertEqual((gain["wins"], gain["sale_rises"]), (1, 0))

    def test_unresolved_holding_keeps_purchase_without_exit_credit(self):
        data = history()
        bar(data, 2, low=95, volume=1)
        held = run_sale(data)
        self.assertEqual(held["status"], "unresolved")
        result = _summary(held)
        self.assertEqual((result["completed"], result["profit_forecast"]["scored"]), (0, 0))
        self.assertEqual(result["profit_forecast"]["unresolved_predictions"], 1)
        for conflict in ({"status": "unfilled"}, {"status": "skipped"}, {"exit": 104},
                         {"sale_labels": {"economic": {"result": "win"}}}, {"exit_quantity": 1},
                         {"label_available_at": "2025-02-06T20:00:00Z"}):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                _summary(dict(held, **conflict))
        # A proposed quantity is not a debit or an executed purchase.
        data = history()
        bar(data, 1, volume=1)
        refused = run_sale(data)
        self.assertGreater(refused["planned_quantity"], 0)
        self.assertEqual(_summary(refused)["states"]["unfilled"], 1)

    def test_issued_sale_labels_and_last_attempt_are_authoritative(self):
        for length in (15, 90):
            data = history(length)
            bar(data, 1, volume=15000, high=109)
            action(data, 2, kind="split", numerator=2, denominator=1)
            bar(data, 2, open=54, low=53, high=55, close=54)
            receipt = run_sale(data)
            self.assertEqual(receipt["reason"], "target_retry")
            self.assertEqual(receipt["exit_quantity"], 2 * receipt["quantity"])
            self.assertEqual(_summary(receipt)["wins"], 1)
            for alter in (
                lambda row: row.update(unfilled=True),
                lambda row: row.update(approval="accepted"),
                lambda row: row["attempts"][-1].update(status="rejected"),
                lambda row: row["attempts"][-1].update(partial=True),
                lambda row: row["sale_labels"]["economic"].update(result="loss"),
                lambda row: row["sale_labels"]["economic"].update(state="partial"),
                lambda row: row["sale_labels"].update(price_rise=False),
                lambda row: row.update(win=False, net_pnl=-1, net_return=-.01),
            ):
                disputed = deepcopy(receipt)
                alter(disputed)
                with self.subTest(length=length, edit=alter), self.assertRaises(ValueError):
                    check_receipt(disputed)
                with self.subTest(length=length, edit=alter), self.assertRaises(ValueError):
                    _summary(disputed)
