"""Simulated account differences at the last jointly valued session."""

import unittest
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.horizon_account import Account
from stock_pick_lab.slot_marks import MarkHistory
from tests.test_horizon_sale import action, bar, history, inputs


class Receipts(MarkHistory):
    def __init__(self, damage=None):
        super().__init__([("original", "confirmed")])
        self.snapshots = {}
        self.damage = damage

    def observe(self, view, books):
        index = len(view.sessions) - 1
        if self.damage:
            self.damage(index, books["original"])
        super().observe(view, books)
        self.snapshots[index] = self.latest

    def records(self, index, name="original"):
        return self.journals[name].cost_records(self.snapshots[index][name])


def replay(*, multiple=1, change=None, through=None, last_signal=201, event="bonus", capital=100000, receipts=None):
    due = last_signal + 15
    data = history(due - 199)
    bar(data, 0, volume=100)
    bar(data, 1, low=95)
    bar(data, 2, volume=300)
    if event == "bonus":
        action(data, 4, kind="bonus", numerator=1, denominator=1)
    elif event == "dividend":
        day = data["sessions"][203]
        action(data, 4, kind="dividend", amount=1, pay_date=day["date"], settled_at=day["close"])
        bar(data, 4, open=99, high=100, low=98, close=99)
    elif event in ("split", "split_target"):
        action(data, 4, kind="split", numerator=2, denominator=1)
        bar(data, 4, open=50, high=55 if event == "split_target" else 51, low=49, close=50)
    elif event == "opening_split":
        action(data, 3, kind="split", numerator=2, denominator=1)
        bar(data, 3, open=50, high=51, low=49, close=50)
    elif event == "target":
        bar(data, 4, high=110)
    elif event == "dispute":
        # A stale review of the first sale comes to light after the second entry.
        action(data, 1, kind="split", numerator=2, denominator=1)
        data["actions"][0]["known_at"] = data["sessions"][203]["decision"]
    elif event == "late":
        bar(data, 4, received_at=data["sessions"][204]["open"])
    elif event == "unknown_costs":
        del data["cost_bps"]
    elif event == "invoice":
        data.update(cost_bps=0, charges={"version": 2, "buy": [], "sell": [],
                                        "session": [{"name": "venue", "fixed": 2, "increment": 1}]})
    market, source, _, _, terms, initial, levels = inputs(data, multiple=multiple, capital=capital)
    source.update(rank=1, levels=levels, expected_gross=.05, original="kept")
    days = market.sessions
    books = {name: Account(Decimal(str(initial)), terms, "rank", False, {}, name, 0, track=True,
                           slot_repricing=receipts is not None)
             for name in ("original", "confirmed")}
    tracker = receipts or MarkHistory([("original", "confirmed")])
    for i in range(199, (through if through is not None else due) + 1):
        view = market.at(i).market()
        for book in books.values():
            if terms.bps is None:
                book.stop(view.as_of, "costs_unknown")
            book.close(view)
        tracker.observe(view, books)
        if event == "missing" and i == last_signal:
            for book in books.values():
                book.stop(view.as_of, "missing_reservation")
        if i in (199, 201):
            for name, book in books.items():
                score = "below_prior" if i == 199 and event != "dispute" else "kept"
                offer = dict(source, volume=100 if i == 199 else 300, score=score)
                if change and name == "confirmed" and i == 201:
                    offer.update(change)
                book.reserve(view, [offer], days[i + 1:i + 16], {})
    result = tracker.report(books, due=days[due], last_signal=days[last_signal])
    return result["confirmed_vs_original"], books, days


class ReceiptTests(unittest.TestCase):
    def test_open_and_closed_receipts_are_exact_and_do_not_change_the_control(self):
        history = Receipts()
        baseline, plain, _ = replay()
        report, books, days = replay(receipts=history)
        self.assertEqual(report, baseline)
        self.assertEqual(books["original"].report(days[216], None), plain["original"].report(days[216], None))
        self.assertNotIn("repriced", plain["original"].sales[0])
        self.assertIsNone(history.latest)
        self.assertIsNone(history.snapshots[203])
        records = history.records(202)
        closed = records[str(days[199]), "XNAS:007.A", "CITY"]
        held = records[str(days[201]), "XNAS:007.A", "CITY"]
        self.assertEqual((closed.entry_day, closed.exit_day, closed.exit_reason, closed.rise),
                         (str(days[200]), str(days[200]), "stop", False))
        self.assertEqual((closed.net, closed.charges, closed.quantity), (Decimal("-4.294002"), Decimal(".196002"), 1))
        self.assertEqual(closed.repriced, (Fraction("-.098"), Fraction(".392008"), Fraction("-4.588008"), False))
        self.assertEqual(closed.repriced, books["original"].sales[0]["repriced"])
        self.assertEqual((closed.stressed_buy, closed.stressed_sale), (Fraction("100.1"), Fraction("95.904")))
        self.assertEqual(closed.income, 0)
        self.assertIsNone(closed.mark)
        self.assertEqual((held.entry_day, held.exit_day, held.exit_reason, held.rise),
                         (str(days[202]), None, None, None))
        self.assertEqual((held.net, held.charges, held.quantity), (Decimal("-.45015"), Decimal(".30015"), 3))
        self.assertEqual(held.repriced, (Fraction("-.15"), Fraction(".6006"), Fraction("-.9006"), False))
        self.assertEqual(held.stressed_buy, Fraction("300.3"))
        self.assertIsNone(held.stressed_sale)
        self.assertEqual((held.mark, held.income), (Fraction(300), Fraction(0)))
        for receipt in (held, closed):
            self.assertTrue(all(type(v) is Fraction for v in receipt.repriced[:3]))
            self.assertIs(type(receipt.repriced[3]), bool)
            self.assertIs(type(receipt.net), Decimal)
            self.assertIs(type(receipt.charges), Decimal)
        with self.assertRaises(AttributeError):
            held.quantity = 99
        with self.assertRaises(TypeError):
            records["new"] = held

    def test_earlier_snapshots_exclude_pending_orders_and_later_settlements(self):
        history = Receipts()
        _, books, days = replay(receipts=history, event=None)
        self.assertEqual(history.records(199), {})
        self.assertEqual(history.records(201, "confirmed"), {})
        self.assertEqual(len(history.records(201)), 1)
        key = str(days[201]), "XNAS:007.A", "CITY"
        self.assertEqual(history.records(216)[key].exit_day, str(days[216]))
        self.assertIsNone(history.records(202)[key].exit_day)
        books["original"].sales[-1].clear()
        self.assertEqual(history.records(216)[key].exit_reason, "time")
        self.assertEqual(history.records(202)[key].repriced[2], Fraction("-.9006"))

    def test_actual_stress_never_reprices_again(self):
        history = Receipts()
        _, books, _ = replay(receipts=history, multiple=2)
        self.assertNotIn("repriced", books["original"].sales[0])
        records = history.records(202)
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r.repriced is None for r in records.values()))

    def test_three_book_cutoff_requires_every_close_but_other_pairs_continue(self):
        view, _, _, _, terms, initial, _ = inputs(history())
        names = ("original", "qualified", "affordable")
        books = {name: Account(Decimal(initial), terms, "rank", False, {}, "original", 0, track=True,
                               slot_repricing=True) for name in names}
        tracker = MarkHistory([names[:2], names[1:]])
        first, second = (view.at(i).market() for i in (199, 200))
        for book in books.values():
            book.close(first)
        tracker.observe(first, books)
        shared = tracker.latest
        self.assertEqual(set(shared), set(names))
        books["affordable"].stop(second.as_of, "missing_session")
        for book in books.values():
            book.close(second)
        tracker.observe(second, books)
        self.assertIsNone(tracker.latest)
        self.assertEqual(tracker.common[names[:2]][0].day, str(second.as_of))
        self.assertEqual(tracker.common[names[1:]][0].day, str(first.as_of))
        self.assertEqual(shared["original"].day, str(first.as_of))

    def test_split_at_open_uses_entered_quantity_instead_of_reserved_units(self):
        history = Receipts()
        _, books, _ = replay(receipts=history, event="opening_split", through=202)
        receipt, = history.records(202, "confirmed").values()
        self.assertEqual(books["confirmed"].lots[0].plan["quantity"], 3)
        self.assertEqual(receipt.quantity, 6)
        self.assertEqual(receipt.stressed_buy, Fraction("300.3"))
        self.assertEqual(receipt.mark, Fraction(300))

    def test_split_and_income_preserve_the_original_entry_debit(self):
        for event in ("split", "dividend"):
            with self.subTest(event=event):
                history = Receipts()
                replay(receipts=history, event=event, through=203)
                before, = history.records(202, "confirmed").values()
                after, = history.records(203, "confirmed").values()
                self.assertEqual(before.repriced, after.repriced)
                self.assertEqual(before.stressed_buy, after.stressed_buy)
                self.assertEqual(after.income, Fraction(3 if event == "dividend" else 0))
                self.assertEqual(after.mark + after.income, Fraction(300))
                self.assertEqual(after.quantity, 3)
                self.assertEqual(after.repriced[2], Fraction("-.9006"))

    def test_unrounded_sale_basis_uses_exit_shares_and_exact_target(self):
        for event, quantity, level in (("split_target", 6, Fraction(54)), ("target", 3, 108 + Fraction(2, 7))):
            with self.subTest(event=event):
                history = Receipts()
                change = None
                if event == "target":
                    stop = 96 - Fraction(1, 7)
                    change = {"stop": float(stop), "target": float(level), "levels": (stop, level)}
                replay(receipts=history, event=event, change=change, through=203)
                sale, = history.records(203, "confirmed").values()
                self.assertEqual((sale.exit_reason, sale.quantity), ("target", 3))
                self.assertEqual(sale.stressed_buy, Fraction("300.3"))
                self.assertEqual(sale.stressed_sale, level * quantity * Fraction(".999"))
                self.assertIsNone(sale.mark)
                self.assertIs(type(sale.income), Fraction)

    def test_same_session_charge_is_billed_once_and_open_receipt_has_no_sale_cost(self):
        history = Receipts()
        replay(receipts=history, event="invoice", through=202)
        closed, held = history.records(202).values()
        self.assertEqual((closed.charges, held.charges), (2, 2))
        self.assertEqual(closed.repriced, (Fraction("-.098"), Fraction(4), Fraction("-8.196"), False))
        self.assertEqual(held.repriced, (Fraction("-.15"), Fraction(4), Fraction("-4.3"), False))

    def test_inconsistent_sale_or_entry_fails_before_it_can_be_saved(self):
        def sale(i, book):
            if i == 200:
                book.sales[0]["repriced"] = (Fraction(), Fraction(), Fraction(), False)

        def entry(i, book):
            if i == 202:
                trade = book.lots[0].position._lot
                trade.buy -= Decimal(".01")
                trade.buy_fee += Decimal(".01")

        for change in (sale, entry):
            with self.subTest(change=change.__name__), self.assertRaises(ValueError):
                replay(receipts=Receipts(change))


class MarkHistoryTests(unittest.TestCase):
    def test_same_unresolved_shares_cancel_without_creating_a_sale(self):
        for multiple, difference in ((1, "4.294002"), (2, "4.588008")):
            with self.subTest(multiple=multiple):
                row, books, days = replay(multiple=multiple)
                self.assertEqual(row["date"], str(days[202]))
                self.assertEqual((row["sessions"], row["excluded_sessions"]), (4, 14))
                self.assertFalse(row["settled"])
                self.assertEqual(Decimal(row["matched_cash_change"]), Decimal(difference))
                self.assertEqual(Decimal(row["equity_change"]), Decimal(difference))
                self.assertEqual(row["shared"]["purchases"], 1)
                self.assertEqual(row["omitted"]["purchases"], 1)
                self.assertEqual(row["added"]["purchases"], 0)
                self.assertEqual(Decimal(row["shared"]["change"]), 0)
                self.assertEqual(Decimal(row["omitted"]["change"]), Decimal(difference))
                for name, side, count in (("original", "before", 1), ("confirmed", "after", 0)):
                    book = books[name]
                    self.assertIsNone(book.report(days[216], None)["ending_cash"])
                    self.assertEqual(book.halt["reason"], "unsupported_action")
                    self.assertEqual(len(book.sales), count)
                    self.assertEqual((row[side]["completed"], row[side]["open"]), (count, 1))
                    self.assertEqual(Decimal(row[side]["cash"]), book.cash)
                    self.assertEqual(Decimal(row[side]["equity"]), book.equity)
                    self.assertEqual(Decimal(row[side]["closed_net"]), -count * Decimal(difference))

    def test_same_security_but_different_funded_quantities_do_not_cancel(self):
        # A three-share reservation consumes the full per-name budget. Only
        # the original lost money earlier, so it can now reserve two shares.
        row, books, _ = replay(capital=3018.015)
        self.assertEqual([book.lots[0].plan["quantity"] for book in books.values()], [2, 3])
        self.assertIsNone(row["matched_cash_change"])
        self.assertEqual(row["shared"]["purchases"], 1)
        self.assertEqual(Decimal(row["shared"]["change"]), Decimal("-.15005"))
        self.assertEqual(Decimal(row["equity_change"]), Decimal("4.143952"))

    def test_same_mark_and_share_count_but_different_protection_do_not_cancel(self):
        change = {"stop": 97., "target": 106., "levels": (Fraction(97), Fraction(106))}
        row, books, _ = replay(change=change)
        self.assertEqual([book.lots[0].plan["quantity"] for book in books.values()], [3, 3])
        self.assertEqual(row["before"]["open_change"], row["after"]["open_change"])
        self.assertEqual(Decimal(row["equity_change"]), Decimal("4.294002"))
        self.assertIsNone(row["matched_cash_change"])

    def test_one_halt_stops_joint_marks_without_shortening_the_other_account(self):
        row, books, days = replay(change={"score": "below_prior"})
        self.assertEqual(books["confirmed"].last, days[216])
        self.assertEqual(row["date"], str(days[202]))
        self.assertFalse(row["settled"])
        self.assertIsNone(row["matched_cash_change"])
        self.assertEqual(row["omitted"]["purchases"], 2)
        self.assertEqual(Decimal(row["omitted"]["change"]), Decimal("4.744152"))
        self.assertEqual(Decimal(row["equity_change"]), Decimal("4.744152"))

    def test_pending_commitments_and_remaining_signal_dates_block_final_comparison(self):
        row, books, days = replay(through=201)
        self.assertEqual(row["date"], str(days[201]))
        self.assertEqual(row["before"]["open"], 0)
        self.assertEqual(row["after"]["open"], 0)
        for book in books.values():
            self.assertEqual(book.report(days[216], None)["pending_orders"], 1)
        self.assertIsNone(row["matched_cash_change"])
        row, _, _ = replay(last_signal=203)
        self.assertIsNone(row["matched_cash_change"])

    def test_open_value_separates_price_entry_fees_and_settled_income_once(self):
        row, _, days = replay(event="dividend", through=203)
        self.assertEqual(row["date"], str(days[203]))
        self.assertFalse(row["settled"])
        for side in ("before", "after"):
            value = row[side]
            for key in ("price_change", "open_fees", "income", "cash", "equity", "closed_net", "open_change"):
                self.assertIsInstance(value[key], str)
            self.assertEqual(Decimal(value["price_change"]), Decimal("-3.15"))
            self.assertEqual(Decimal(value["open_fees"]), Decimal(".30015"))
            self.assertEqual(Decimal(value["income"]), 3)
            self.assertEqual(Decimal(value["open_change"]), Decimal("-.45015"))
            self.assertEqual(Decimal(value["equity"]), Decimal(value["cash"]) + 300)

    def test_identical_current_holdings_cannot_cancel_a_disputed_earlier_sale(self):
        row, books, days = replay(event="dispute")
        self.assertEqual(row["date"], str(days[202]))
        for book in books.values():
            self.assertEqual(book.halt["reason"], "disputed_sale_action")
            self.assertEqual(book.halt["ex_date"], str(days[200]))
            self.assertEqual((len(book.sales), len(book.lots)), (1, 1))
        self.assertEqual(Decimal(row["equity_change"]), 0)
        self.assertIsNone(row["matched_cash_change"])

    def test_same_day_missing_signal_after_a_valid_close_prevents_cash_comparison(self):
        row, books, days = replay(event="missing", last_signal=202)
        self.assertEqual(row["date"], str(days[202]))
        for book in books.values():
            self.assertEqual(book.halt["reason"], "missing_reservation")
            self.assertEqual(book.halt["date"], row["date"])
            self.assertTrue(book.lots[0].entered)
        self.assertEqual(Decimal(row["equity_change"]), Decimal("4.294002"))
        self.assertIsNone(row["matched_cash_change"])

    def test_late_quote_cannot_repair_the_joint_history_and_missing_costs_give_no_mark(self):
        row, books, days = replay(event="late")
        self.assertEqual(row["date"], str(days[202]))
        self.assertEqual(row["excluded_sessions"], 14)
        self.assertTrue(all(book.halt["reason"] == "missing_session" for book in books.values()))
        self.assertIsNone(replay(event="unknown_costs")[0])

    def test_post_split_mark_uses_held_shares_without_rebilling_the_purchase(self):
        row, books, days = replay(event="split", through=203)
        self.assertEqual(row["date"], str(days[203]))
        self.assertEqual(books["original"].lots[0].position.value, 300)
        for side in ("before", "after"):
            value = row[side]
            self.assertEqual(Decimal(value["price_change"]), Decimal("-.15"))
            self.assertEqual(Decimal(value["open_fees"]), Decimal(".30015"))
            self.assertEqual(Decimal(value["open_change"]), Decimal("-.45015"))
            self.assertEqual(Decimal(value["income"]), 0)

    def test_settled_accounts_have_an_actual_equity_difference_without_a_conditional_one(self):
        row, books, days = replay(event=None)
        self.assertTrue(row["settled"])
        self.assertIsNone(row["matched_cash_change"])
        self.assertEqual((row["date"], row["sessions"], row["excluded_sessions"]), (str(days[216]), 18, 0))
        self.assertEqual((row["before"]["completed"], row["after"]["completed"]), (2, 1))
        self.assertEqual(Decimal(row["equity_change"]), books["confirmed"].cash - books["original"].cash)
