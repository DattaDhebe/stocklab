"""One-lot sensitivity is descriptive and never changes a funded paper order."""

import unittest
from decimal import Decimal as D
from unittest.mock import Mock

from tests.test_horizon_allocation import market, offer, plans
from tests.test_horizon_sale import bar, history, inputs
from tests.test_order_review import account, reviewed


def fixed_ticket():
    return {"version": 1, "buy": [], "sell": [{"name": "ticket", "increment": 1e-7, "fixed": .8950025}]}


class LotSensitivityTests(unittest.TestCase):
    def test_fixed_ticket_exact_zero_and_tiny_signs_never_resize_two_share_order(self):
        view = market(charges=fixed_ticket())
        for move, status, gain in (
            (.01, "nonpositive", "0"),
            (.009999999999999998, "nonpositive", "-0.0000000000000001989005"),
            (.010000000000000002, "positive", "0.0000000000000001989005"),
        ):
            with self.subTest(move=move):
                rows = [offer(volume=200, expected_gross=move)]
                plan, = reviewed(view, rows)
                detail = plan.pop("order_review")
                self.assertEqual([plan], plans(view, rows))
                self.assertEqual(plan["quantity"], 2)
                self.assertGreater(D(detail["gain"]), 0)
                self.assertEqual(detail["one_lot_less"], {"status": status, "lot_size": 1, "quantity": 1,
                                                          "gain": gain, "charges": "0.8950025"})

    def test_rounded_mixed_fees_and_session_charge_are_reinvoiced(self):
        fees = {"version": 2, "buy": [], "sell": [{"name": "ticket", "increment": .1, "fixed": .5, "bps": 17}],
                "session": [{"name": "tax", "increment": 1, "bps": 30}]}
        plan, = reviewed(market(charges=fees), [offer(volume=200)])
        detail = plan["order_review"]
        self.assertEqual(detail["charges"], "2.9")
        # One share incurs a rounded 0.7 ticket and 1 on the combined session invoice.
        self.assertEqual(detail["one_lot_less"], {"status": "positive", "lot_size": 1, "quantity": 1,
                                                  "gain": "3.1730125", "charges": "1.7"})

    def test_venue_and_listing_lots_use_raw_quote_scale_even_after_a_quantity_veto(self):
        view = market(lot_size=100, unit_scale=.01)
        single, = reviewed(view, [offer(volume=19999)])
        self.assertEqual(single["quantity"], 100)
        self.assertEqual(single["order_review"]["one_lot_less"], {
            "status": "single_lot", "lot_size": 100, "quantity": 0, "gain": None, "charges": None,
        })
        rows = [offer(lot_size=25, volume=5000)]
        for approved in (True, False):
            check = Mock(return_value=approved)
            plan, = reviewed(view, rows, quantity_check=check)
            check.assert_called_once_with(view.as_of, "XNAS:A", 50, 100)
            self.assertEqual(plan["quantity"], 50 if approved else 0)
            detail = plan["order_review"]
            self.assertEqual(detail["stage"], "reserved" if approved else "quantity")
            self.assertEqual(detail["one_lot_less"], {"status": "positive", "lot_size": 25, "quantity": 25,
                                                      "gain": "1.218253125", "charges": "0"})

    def test_stress_changes_sizing_but_not_ordinary_slippage_or_rates(self):
        view = market(cost_bps=20, buy_tax_bps=20, sell_tax_bps=10)
        for multiple, size, gain, fees in ((1, 99, "9.575550257", "48.896321243"),
                                           (2, 98, "9.4778405605", "48.3973791895")):
            with self.subTest(multiple=multiple):
                plan, = reviewed(view, [offer(expected_gross=.007)], multiple)
                self.assertEqual(plan["quantity"], size)
                self.assertEqual(plan["order_review"]["one_lot_less"], {
                    "status": "positive", "lot_size": 1, "quantity": size - 1, "gain": gain, "charges": fees,
                })

    def test_optimizer_keeps_selected_orders_and_omits_earlier_refusals(self):
        view = market()
        rows = [offer(expected_gross=.03), offer("B", 2, expected_gross=.09), offer("C", 3)]
        results = reviewed(view, rows, allocation="optimize")
        denied, best, third = [p.pop("order_review") for p in results]
        self.assertEqual(results, plans(view, rows, allocation="optimize"))
        self.assertNotIn("one_lot_less", denied)
        for selected in (best, third):
            self.assertEqual(selected["one_lot_less"]["quantity"], 98)
        for row, stage in ((offer(volume=99), "sizing"), (offer(expected_gross=0), "cost_hurdle")):
            plan, = reviewed(view, [row])
            self.assertEqual(plan["order_review"]["stage"], stage)
            self.assertNotIn("one_lot_less", plan["order_review"])

    def assert_groups(self, report, group=None, **counts):
        empty = {"reserved": 0, "unfilled": 0, "pending": 0, "open": 0, "unresolved": 0,
                 "completed": 0, "wins": 0, "rises": 0, "net_pnl": None}
        expected = {key: empty.copy() for key in ("positive", "single_lot", "nonpositive")}
        if group:
            expected[group].update(reserved=1, **counts)
        self.assertEqual(report["lot_test"], expected)
        self.assertEqual(sum(r["reserved"] for r in expected.values()), report["reserved"])

    def test_zero_detail_still_tracks_pending_open_unfilled_and_unresolved_orders(self):
        for state in ("open", "unfilled", "unresolved"):
            with self.subTest(state=state):
                data = history()
                if state == "unfilled":
                    bar(data, 1, volume=1)
                elif state == "unresolved":
                    del data["bars"][400]
                book, view = account(data, detail=0)
                before = book.order_report()
                self.assertFalse(before["details"])
                self.assert_groups(before, "positive", pending=1)
                book.close(view)
                self.assert_groups(book.order_report(), "positive", **{state: 1})
                self.assert_groups(before, "positive", pending=1)

    def test_unsized_and_cost_refused_offers_are_never_counted_as_orders(self):
        for changes in ({"original": "rejected"}, {"volume": 99}, {"expected_gross": 0}):
            with self.subTest(changes=changes):
                book, _ = account(history(), **changes)
                audit = book.order_report()
                self.assertNotIn("one_lot_less", audit["details"][0])
                self.assert_groups(audit)

    def test_actual_sale_cash_and_ledger_unchanged_at_any_detail_limit(self):
        for group, data, changes, net, won in (
            ("nonpositive", history(cost_bps=0, charges=fixed_ticket()), {"volume": 200, "expected_gross": .01},
             "14.8969975", 1),
            ("single_lot", history(lot_size=100, unit_scale=.01), {"volume": 19999}, "7.688004", 1),
            ("positive", history(), {}, "-425.106198", 0),
        ):
            with self.subTest(group=group):
                bar(data, 1, **({"high": 109} if won else {"low": 95}))
                accounts, digests = [], []
                for enabled, limit in ((False, 5), (True, 5), (True, 0)):
                    book, first = account(data, detail=limit, enabled=enabled, **changes)
                    book.close(first)
                    accounts.append((book.report(first.as_of, None)["ledger_id"], book.cash, book.sales))
                    if enabled:
                        audit = book.order_report()
                        digests.append(audit["digest"])
                        self.assert_groups(audit, group, completed=1, wins=won, rises=won, net_pnl=net)
                self.assertEqual(accounts[0], accounts[1])
                self.assertEqual(accounts[0], accounts[2])
                self.assertEqual(digests[0], digests[1])

    def test_price_rise_is_not_a_net_win_after_charges(self):
        data = history()
        bar(data, 15, close=100.2)
        book, _ = account(data, detail=0)
        view = inputs(data)[0]
        for index in range(200, 215):
            book.close(view.at(index).market())
        self.assert_groups(book.order_report(), "positive", completed=1, rises=1, net_pnl="-9.9296901")

    def test_repeated_ticker_partitions_sales_by_signal_even_when_details_are_omitted(self):
        fees = {"cost_bps": 0, "charges": fixed_ticket()}
        book, _ = account(history(**fees), detail=0, volume=200, expected_gross=.01)
        template = book.lots[0].row.copy()
        data = history(18, **fees)
        for day in (1, 2, 3):
            bar(data, day, high=109)
        bar(data, 4, low=95)
        view = inputs(data)[0]
        for index, (volume, move) in enumerate(((100, .05), (300, .05), (200, .01)), start=200):
            close = view.at(index).market()
            book.close(close)
            row = dict(template, volume=volume, expected_gross=move)
            book.reserve(close, [row], view.sessions[index + 1:index + 16], {})
        before = book.order_report()["lot_test"]["nonpositive"]
        self.assertEqual((before["pending"], before["net_pnl"]), (1, "14.8969975"))
        book.close(view.at(203).market())
        report = book.order_report()
        self.assertEqual(report["details_omitted"], 4)
        groups = report["lot_test"]
        for label, count, net in (("single_lot", 1, "7.0009975"), ("positive", 1, "22.7929975"),
                                  ("nonpositive", 2, "5.805995")):
            self.assertEqual(groups[label], {
                "reserved": count, "unfilled": 0, "pending": 0, "open": 0, "unresolved": 0,
                "completed": count, "wins": 1, "rises": 1, "net_pnl": net,
            })
        self.assertEqual(sum(D(r["net_pnl"]) for r in groups.values()), book.cash - book.initial)
