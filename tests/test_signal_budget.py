"""A later auction or report cannot fund an earlier hypothetical purchase."""

import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace

from stock_pick_lab.economics import _Portfolio, _terms
from stock_pick_lab.minute_account import Sale, simulate_day
from stock_pick_lab.minute_replay import _pair, _Training
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_funding import audit, book, market_for
from tests.test_minute_account import A, B, T, orders, quote, setup


def invest(account, tape, index, *, period=None, multiple=1):
    return account.step(tape, index, period or tape.sessions[index + 1:index + 6], tape.rows,
                        _terms(tape, None, 100000, multiple), tape.series, None)


class DailyBudgetTests(unittest.TestCase):
    def test_no_borrowing_future_cash_or_early_stop_proceeds(self):
        for early in (False, True):
            tape = Tape(n=10)
            tape.edit(5, close=101)
            if early:
                tape.edit(1, low=94)
            account = _Portfolio(100000)
            sale, = invest(account, tape, 199)
            self.assertEqual(sale.reason, "stop" if early else "time")
            prior = account.report()
            with self.assertRaisesRegex(ValueError, "overlap"):
                invest(account, tape, 203)
            self.assertEqual(account.report(), prior)
            next_sale, = invest(account, tape, 204)
            self.assertEqual(next_sale.status, "completed")

    def test_window_cannot_skip_a_price_or_delay_the_fifth_mark(self):
        tape = Tape(n=6)
        tape.edit(3, low=90)
        for dropped in (200, 202, 204):
            period = tuple(d for i, d in enumerate(tape.sessions) if i >= 200 and i != dropped)
            account = _Portfolio(100000)
            with self.subTest(dropped=dropped), self.assertRaisesRegex(ValueError, "session"):
                invest(account, tape, 199, period=period)
            self.assertEqual(account.cash, account.initial)
            self.assertFalse(account.marks)

    def test_wrong_terminal_evidence_cannot_replace_a_window_loss(self):
        data = fixture(count=206)
        original = data["bars"][400]
        data["bars"].append(dict(original, revision=1, received_at=data["sessions"][205]["decision"]))
        original["low"] = 90
        market = market_for(data)
        rows, signals = market.candidates(199), market.signal_series(199)
        args = market, 199, market.sessions[200:205], rows, _terms(market, None, 100000), signals
        account = _Portfolio(100000)
        sale, = account.step(*args, market.at(204))
        self.assertEqual(sale.reason, "stop")
        self.assertLess(sale.profit, 0)
        other = market_for(fixture(count=206))
        for replacement in (market.at(205), market.at(203), None, other.at(204)):
            account = _Portfolio(100000)
            with self.assertRaisesRegex(ValueError, "evidence"):
                account.step(*args, replacement)
            self.assertFalse(account.marks)
            self.assertEqual(account.cash, account.initial)

    def test_opening_cannot_expand_a_funded_quantity_or_promote_a_blocked_issuer(self):
        for multiple in (1, 2):
            tape = Tape(names=("A", "B"))
            tape.rows[1]["issuer"] = "A"
            tape.edit(1, open=99.5)
            account = _Portfolio(100000)
            first, blocked = invest(account, tape, 199, multiple=multiple)
            self.assertEqual((first.status, first.quantity), ("completed", 99))
            self.assertEqual(blocked.reason, "duplicate_issuer")
            # An independent label sizes from a frozen money budget at the
            # actual open. The shared account reserves whole shares earlier.
            self.assertEqual(tape.outcome()["quantity"], 100)
            for changes, reason in (({"open": 101}, "open_gap"), ({"open": 100, "volume": 9800}, "entry_capacity")):
                tape.edit(1, **changes)
                account = _Portfolio(100000)
                first, second = invest(account, tape, 199, multiple=multiple)
                self.assertEqual((first.status, first.reason), ("unfilled", reason))
                self.assertEqual(second, blocked)
                self.assertEqual(account.cash, account.initial)

    def test_unused_sector_budget_never_returns_to_the_same_shortlist(self):
        tape = Tape(names=("A", "B"))
        for row, prior in zip(tape.rows, (101, 99), strict=True):
            row["sector"] = "utilities"
            tape.edit(-10, row["ticker"], close=prior)
        for gap in (99.5, 101):
            tape.edit(1, open=gap)
            first, second = invest(_Portfolio(100000), tape, 199)
            self.assertEqual(first.status, "completed" if gap == 99.5 else "unfilled")
            # At least one more share could fit at the actual debit, but no
            # whole lot for B fit under the shared sector ceiling at signal time.
            self.assertGreater(10000 - first.outlay, 101)
            self.assertEqual((second.ticker, second.status, second.reason), ("XNAS:B", "skipped", "size_below_lot"))

    def test_future_price_and_volume_revisions_cannot_change_either_original_reservation(self):
        data = fixture("XLON", "Europe/London", "GBP", unit_scale=.01, lot_size=10, count=210)
        market = market_for(data)
        schedule = book(market, 199, 204)
        before = audit(market, schedule)
        data["bars"].extend(dict(data["bars"][i * 2], revision=1, low=90, volume=1,
                                 received_at=data["sessions"][205]["close"]) for i in (199, 204))
        after = audit(market_for(data), schedule)
        for cost in ("normal", "doubled"):
            for arm in ("original", "filtered"):
                self.assertEqual(before[cost][arm]["completed"], 2)
                self.assertEqual(before[cost][arm], after[cost][arm])


def segment(start, price=100, fill=100, *, sale_delay=2_000_000):
    rows = {ticker: [quote() for _ in range(150)] for ticker in (A, B)}
    rows[A][110] = quote(price)
    rows[A][111] = quote(fill)
    rows[A][112] = quote(high=116, closed=sale_delay)
    offers = [setup(A, score=2, target=115, stop=95), setup(B)]
    return SimpleNamespace(start=start, date=str(start.date()), rows=rows, signals={105: offers})


class MinuteBudgetTests(unittest.TestCase):
    def setUp(self):
        self.panel = SimpleNamespace(capital=100000*T, cost_bps=20, fixed_fee=T, lots={A: 10, B: 1})
        self.start = datetime(2025, 1, 1, tzinfo=UTC)

    def replay(self, session, *, means=None):
        return simulate_day(self.panel, session, self.panel.capital, ranking="technical", stress=1,
                            delay=1, reserve=10, means=means)

    def test_gap_may_shrink_or_cancel_only_the_original_instruction(self):
        for means in (None, {(A, "momentum"): Fraction(1), (B, "momentum"): Fraction(1)}):
            original = orders(self.replay(segment(self.start), means=means), "candidate")
            self.assertEqual([(r["ticker"], r["quantity"]) for r in original], [(A, 90), (B, 0)])
            for price, fill, expected, status in (
                    (99, 99, 90, "filled"), (101, 99, 80, "filled"),
                    (101, 102, 80, "rejected"), (115, 100, 0, "withheld")):
                with self.subTest(price=price, fill=fill, learned=bool(means)):
                    result = self.replay(segment(self.start, price, fill), means=means)
                    self.assertEqual(orders(result, "candidate"), original)
                    attempt, = orders(result, "buy" if expected else "veto")
                    self.assertEqual((attempt["ticker"], attempt["quantity"], attempt["status"]),
                                     (A, expected, status))
                    if status != "filled":
                        self.assertFalse(result.sales)
                        self.assertEqual(result.cash, self.panel.capital)

    def test_unpublished_sale_cannot_free_the_only_slot(self):
        for late in (False, True):
            session = segment(self.start, sale_delay=130_000_000 + int(late))
            session.signals.update({115: [setup(B, 115)], 120: [setup(B, 120)]})
            result = self.replay(session)
            attempts = orders(result, "buy")
            self.assertEqual([r["minute"] for r in attempts], [111, 126 if late else 121])
            self.assertEqual(orders(result, "candidate")[2]["reason"], "slot_busy" if late else None)

    def test_future_marks_leave_the_fixed_and_learned_shortlists_unchanged(self):
        self.panel.sessions = [segment(self.start + timedelta(days=i)) for i in range(21)]
        self.panel.coverage = {"training_sessions": 20}
        settings = {"policy": "delayed", "stress": 1, "ranking": "technical"}
        before = _pair(self.panel, settings, 20)
        self.panel.sessions[-1].rows[A][112] = quote(low=92)
        after = _pair(self.panel, settings, 20)
        self.assertEqual(before[1]["fold_digest"], after[1]["fold_digest"])
        for old, new in zip(before, after, strict=True):
            self.assertEqual((old["wins"], new["losses"]), (1, 1))
            self.assertEqual(old["last_events"][:-1], new["last_events"][:-1])

    def test_training_fold_cannot_reopen_with_an_earlier_cutoff(self):
        training = _Training()
        sales = [Sale(A, "momentum", 1, 2, 3, self.start)] * 20
        means, _ = training.freeze(sales, self.start + timedelta(microseconds=1))
        self.assertEqual(means, {(A, "momentum"): Fraction(1, 3)})
        with self.assertRaisesRegex(ValueError, "cutoff"):
            training.freeze(sales, self.start)
        with self.assertRaisesRegex(ValueError, "inventory"):
            training.freeze([], self.start + timedelta(days=1))
        self.assertEqual(training.freeze(sales, self.start + timedelta(days=1))[0], means)
