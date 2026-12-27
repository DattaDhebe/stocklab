"""Only settled exits can supply training labels or matched forecast grades."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab import deviation_metrics, spacing_metrics
from stock_pick_lab.economics import _sensitivity_bill, _Terms
from stock_pick_lab.gross_correction import GrossEstimate, match_returns
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_account_metrics import sales_summary
from stock_pick_lab.horizon_comparison import _outcome
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.peer_learning import PeerWalk
from stock_pick_lab.peer_metrics import _disposition
from tests.test_deviation_metrics import offer as deviation_offer
from tests.test_deviation_metrics import settled
from tests.test_evidence import fixture
from tests.test_funded_matches import candidate, comparison
from tests.test_horizon_funding import market
from tests.test_horizon_sale import action, bar, history, inputs, run_sale
from tests.test_horizon_walk import FORECAST, VIEW
from tests.test_peer_learning import features
from tests.test_quantity_accounts import Pool, compare, row
from tests.test_spacing_metrics import offer as spacing_offer

_KEY = ("2025-02-03", "XTKS:001", "DELTA")


def _book(row, **fields):
    return SimpleNamespace(sales=[row], price_returns=[Decimal(".0035")], **fields)


def _match(method, book):
    if method == "gross":
        estimate = GrossEstimate(date.fromisoformat(_KEY[0]), *_KEY[1:], 1, Decimal(".02"), Decimal(".01"), True)
        offer = dict(spacing_offer(), gross_fit="kept", gross_estimate=estimate)
        return match_returns({_KEY: offer}, {"spaced": book, "gross_fit": book})
    if method == "spacing":
        books = {"refit": book, "delayed": book, "spaced": book}
        return spacing_metrics.funded_sales({_KEY: spacing_offer()}, books)
    return deviation_metrics.funded_sales({_KEY: deviation_offer()}, {"refit": book, "deviation": book})


class SaleRefusalTests(unittest.TestCase):
    def test_fractional_adjustments_cannot_give_a_zero_rate_a_negative_tax(self):
        with localcontext(prec=80):
            adjusted = Decimal(22847) / 21
            terms = _Terms(17, Decimal(1), 1, 0, 0)
            for side in ("buy", "sell"):
                invoice = _sensitivity_bill(terms, side, adjusted)
                self.assertEqual(dict(invoice.lines), {"fee": invoice.total, "tax": 0})

    def test_funded_matching_cannot_grade_a_veto_with_copied_proceeds(self):
        completed = settled()
        for method in ("deviation", "spacing", "gross"):
            self.assertTrue(_match(method, _book(completed)))
            for change in ({"reason": "entry_capacity"}, {"reason": " OPEN--Gap "}, {"status": "unfilled"},
                           {"blocked_by": "volume"}, {"reasons": ["skipped"]}, {"stage": "reservation"},
                           {"repriced": {"status": "unresolved"}}):
                disputed = dict(completed, **change)
                with self.subTest(method=method, change=change), self.assertRaises(ValueError):
                    _match(method, _book(disputed))
        with self.assertRaises(ValueError):
            sales_summary([dict(completed, repriced={"status": "unfilled"})])

    def test_tracked_dispositions_must_describe_the_same_funded_sale(self):
        row = settled()
        for method in ("deviation", "spacing", "gross"):
            original = _book(row, trail={_KEY: ("completed", "time", 1)})
            self.assertEqual(_match(method, original), _match(method, _book(row)))
            for trail in ({}, {_KEY: ("completed", "open_gap", 1)}, {_KEY: ("completed", "time", 2)},
                          {_KEY: ("unfilled", "entry_capacity", 1)}, {_KEY: ("completed", "time", True)}):
                with self.subTest(method=method, trail=trail), self.assertRaises(ValueError):
                    _match(method, _book(row, trail=trail))
            # Other offers can legitimately be pending, refused or halted mid-holding.
            original.trail.update({("2025-02-04", "XTKS:002", "A"): ("reservation", "reservation", 1),
                                   ("2025-02-04", "XTKS:003", "B"): ("unfilled", "entry_capacity", 2),
                                   ("2025-02-04", "XTKS:004", "C"): ("entry", "entry", 3)})
            self.assertEqual(_match(method, original), _match(method, _book(row)))

    def test_feedback_and_quantity_cannot_reuse_a_conflicting_disposition(self):
        original = Account.report

        def dispute(book, *args):
            report = original(book, *args)
            if book.trail and book.sales:
                sale = book.sales[0]
                key = sale["signal_date"], sale["ticker"], sale["issuer"]
                book.trail[key] = "completed", "entry_capacity", sale["rank"]
            return report

        view = market(fixture(count=282))
        with patch.object(Account, "report", dispute):
            with self.subTest("feedback"), self.assertRaises(ValueError):
                comparison(view, {252: [candidate(view, 252)]})
            with self.subTest("quantity"), self.assertRaises(ValueError):
                compare(view, {252: [row(view, 252)]}, Pool())

    def test_gross_forecast_requires_the_booked_price_direction(self):
        self.assertTrue(_match("gross", _book(settled("-.1"))))  # fees reverse a price gain
        book = _book(settled())
        book.price_returns[0] = Decimal("-.0035")
        with self.assertRaises(ValueError):
            _match("gross", book)

    def test_nested_refusals_do_not_enter_protected_metrics_or_later_peer_fit(self):
        data = history()
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=55, high=56, low=54, close=55)
        row = run_sale(data)
        self.assertEqual(summarize([(FORECAST, row, None)])["wins"], 1)
        start = date.fromisoformat(data["sessions"][199]["date"])
        end = date.fromisoformat(data["sessions"][-1]["date"])
        peer = PeerWalk()
        peer.begin(start)
        decision = peer.project(FORECAST, features())
        for change in (
            lambda s: s["buy_charges"].update(status="unfilled"),
            lambda s: s["sell_charges"].update(blocked_by="volume"),
            lambda s: s["sell_charges"]["lines"].update(reason="entry_risk"),
            lambda s: s["sell_charges"]["lines"].update(tax=-1e-80),
            lambda s: s["adjustments"][0].update(reasons=["unresolved"]),
            lambda s: s["attempts"][-1].update(target_capped="refused"),
        ):
            disputed = deepcopy(row)
            change(disputed)
            with self.subTest(change=change):
                for check in (_outcome, _disposition):
                    with self.assertRaises(ValueError):
                        check(disputed)
                with self.assertRaises(ValueError):
                    summarize([(FORECAST, disputed, None)])
                with self.assertRaises(ValueError):
                    peer.record(decision, end, dict(VIEW, normal=disputed))
        peer.record(decision, end, dict(VIEW, normal=row))
        peer.begin(end + timedelta(days=1))

    def test_retry_cannot_supply_an_outcome_before_the_unblocked_opening(self):
        data = history()
        bar(data, 1, high=108, volume=15000)
        bar(data, 2, open=105, high=106)
        receipt = replay_sale(*inputs(data), retry_after_receipt=True)
        self.assertEqual(receipt["reason"], "target_retry")
        self.assertEqual(_disposition(receipt)[0], "completed")
        premature = dict(receipt, label_available_at=receipt["target_refusal_received_at"])
        with self.assertRaises(ValueError):
            _disposition(premature)

    def test_separate_cost_refusal_does_not_cancel_a_verified_ordinary_grade(self):
        start, maturity = date(2022, 1, 1), date(2022, 1, 16)
        walk = WalkForward()
        walk.begin(start)
        decision = walk.project(.55, .55, FORECAST)
        refused = {"status": "unfilled", "reason": "slipped_gap"}
        walk.record(decision, maturity, dict(VIEW, doubled=refused))
        walk.begin(maturity + timedelta(days=1))
        self.assertEqual(walk.fit.sales, 1)
