"""Simulated account differences at the last jointly valued session."""

import unittest
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.horizon_account import Account
from tests.test_horizon_sale import action, bar, history, inputs


def replay(*, multiple=1, change=None, through=None, last_signal=201, event="bonus", capital=100000):
    from stock_pick_lab.slot_marks import MarkHistory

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
    elif event == "split":
        action(data, 4, kind="split", numerator=2, denominator=1)
        bar(data, 4, open=50, high=51, low=49, close=50)
    elif event == "dispute":
        # A stale review of the first sale comes to light after the second entry.
        action(data, 1, kind="split", numerator=2, denominator=1)
        data["actions"][0]["known_at"] = data["sessions"][203]["decision"]
    elif event == "late":
        bar(data, 4, received_at=data["sessions"][204]["open"])
    elif event == "unknown_costs":
        del data["cost_bps"]
    market, source, _, _, terms, initial, levels = inputs(data, multiple=multiple, capital=capital)
    source.update(rank=1, levels=levels, expected_gross=.05, original="kept")
    days = market.sessions
    books = {name: Account(Decimal(str(initial)), terms, "rank", False, {}, name, 0, track=True)
             for name in ("original", "confirmed")}
    tracker = MarkHistory([("original", "confirmed")])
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
