"""Reconcile detached simulator receipts before independent and matched scoring."""

import unittest
from copy import deepcopy
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.horizon_comparison import Comparison
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.sale_labels import sale_labels
from tests.test_horizon_comparison import forecasts
from tests.test_horizon_sale import action, bar, history, run_sale


class ReceiptReconciliationTests(unittest.TestCase):
    def reject(self, sale):
        audit = Comparison()
        with self.subTest(scoring="independent"), self.assertRaises(ValueError):
            summarize([({}, sale, None)])
        with self.subTest(scoring="matched"), self.assertRaises(ValueError):
            audit.add(forecasts(True, True), sale)
        self.assertEqual(audit.report()["completed"], 0)

    def test_cash_and_returns_cannot_be_changed_even_when_signs_match(self):
        data = history()
        bar(data, 15, close=101)
        sale = run_sale(data)
        for field, value in (("net_pnl", 10000000), ("net_return", 10), ("outlay", 1),
                             ("costs", 0), ("distributions", 100)):
            with self.subTest(field=field):
                self.reject(dict(sale, **{field: value}))
        for key in ("price", "economic"):
            with self.subTest(label=key):
                changed = deepcopy(sale)
                changed["sale_labels"][key]["net_return_pct"] *= 2
                self.reject(changed)

    def test_invoices_must_reconcile_at_line_and_combined_bill_levels(self):
        sale = run_sale(history())
        for side in ("buy_charges", "sell_charges"):
            for change_total in (False, True):
                with self.subTest(side=side, change_total=change_total):
                    changed = deepcopy(sale)
                    bill = changed[side]
                    bill["lines"]["fee"] += 1
                    if change_total:
                        bill["total"] += 1
                    self.reject(changed)

    def test_a_sale_fee_can_exactly_consume_the_proceeds(self):
        # Three shares sell for 299.85. The displayed fee rounds up and
        # the displayed 300.15 purchase rounds down in binary.
        fee = {"name": "ticket", "fixed": 299.85, "increment": .01}
        data = history(cost_bps=0, charges={"version": 1, "buy": [], "sell": [fee]})
        sale = run_sale(data, capital=303)
        self.assertEqual(summarize([({}, sale, None)])["mean_net_return_pct"], -100)

    def test_rewritten_labels_must_still_match_share_adjusted_turnover(self):
        sale = run_sale(history())
        labels = sale_labels(buy_gross=Decimal("9904.95"), sell_gross=Decimal("9890.05"),
                             buy_cost=Decimal("9.90495"), sell_cost=Decimal("9.89505"),
                             settled_income=Decimal(0))
        sale.update(sale_labels=labels, net_pnl=-34.7, net_return=-34.7 / sale["outlay"])
        self.reject(sale)

    def test_no_win_from_an_invented_dividend(self):
        sale = run_sale(history())
        self.assertFalse(sale["win"])
        labels = sale_labels(buy_gross=Decimal("9904.95"), sell_gross=Decimal("9895.05"),
                             buy_cost=Decimal("9.90495"), sell_cost=Decimal("9.89505"),
                             settled_income=Decimal(100))
        sale.update(sale_labels=labels, net_pnl=70.3, net_return=70.3 / sale["outlay"], win=True)
        for income in (0, 100):
            with self.subTest(income=income):
                self.reject(dict(sale, distributions=income))

    def test_scaled_distribution_must_match_the_entitled_shares(self):
        data = history(unit_scale=.01)
        action(data, 2, kind="dividend", amount=1)
        payment = data["sessions"][206]
        data["actions"][0].update(pay_date=payment["date"], settled_at=payment["close"])
        for multiple in (1, 2):
            with self.subTest(multiple=multiple):
                sale = run_sale(data, multiple=multiple)
                self.assertEqual(summarize([({}, sale, None)])["wins"], 1)
                sale["adjustments"][0]["credit"] *= 2
                self.reject(sale)

    def test_aggregate_booked_cash_before_rounding_overlapping_sales(self):
        data = history(cost_bps=0)
        bar(data, 1, low=100)
        audit = Comparison()
        observations = []
        for sign in (-1, 1):
            target = (Fraction("100.05") + Fraction(sign, 100) + Fraction(1, 10**24)) / Fraction(".9995")
            sale = run_sale(data, levels=((300 - target) / 2, target))
            self.assertEqual(sale["net_pnl"], sign * .99)
            observations.append(({}, sale, None))
            audit.add(forecasts(True, True), sale)
        with localcontext(prec=4) as host:
            host.traps[Inexact] = True
            report, matched = summarize(observations), audit.report()
        for result in (report, matched["models"]["score"]["kept"], matched["score_minus_original"]["shared"]):
            with self.subTest(result=result):
                self.assertEqual(result["mean_net_pnl"], 9.9e-23)
