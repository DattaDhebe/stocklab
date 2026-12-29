"""Verify each lot's original intraday trigger, blocked attempts and settlement clock."""

import json
import unittest
from datetime import timedelta, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab.minute_account import _Account, simulate_day
from tests.test_minute_account import A, B, quote, setup
from tests.test_minute_pending import (
    MINUTE,
    START,
    STOCK,
    TICK,
    exits,
    observed,
    simulate,
)


def edit_latest(account, **changes):
    account.events[-1].update(changes)
    index, _ = account.held.receipts[-1]
    account.held.receipts[-1] = index, json.dumps(account.events[-1], allow_nan=False)


def erase_latest(account):
    account.held.receipts.pop()
    account.events.pop()


class PendingStepTests(unittest.TestCase):
    def reject(self, changes, minute, edit, **options):
        sell = _Account.sell

        def damage(account, i, used):
            if i == minute:
                edit(account)
            return sell(account, i, used)

        with patch.object(_Account, "sell", damage), self.assertRaises(ValueError):
            simulate(changes, **options)

    def test_erased_stop_cannot_turn_a_rebound_into_a_target(self):
        def lose_stop(account):
            erase_latest(account)
            account.held.protection = None

        changes = {112: observed(low=95, volume=1), 113: observed(124), 114: observed(94)}
        for strict in (False, True):
            clean = simulate(changes, strict=strict)
            self.assertTrue(all(e["trigger"] == "stop" for e in exits(clean)))
            self.reject(changes, 113, lose_stop, strict=strict)

    def test_missing_or_rewritten_retry_before_a_fill_or_unresolved_end(self):
        for final in (observed(94), observed(94, volume=1)):
            changes = {112: observed(high=113, volume=1), 113: observed(volume=0),
                       **{i: final for i in range(114, 150)}}
            for alter in (erase_latest, lambda a: edit_latest(a, minute=112),
                          lambda a: edit_latest(a, available_at=START.isoformat()),
                          lambda a: edit_latest(a, received_at=START.isoformat()),
                          lambda a: edit_latest(a, signal=100), lambda a: edit_latest(a, quantity=0),
                          lambda a: edit_latest(a, fee=1), lambda a: edit_latest(a, cash=a.cash + 1),
                          lambda a: edit_latest(a, trigger="stop"), lambda a: edit_latest(a, ticker="XTEST:ELSE"),
                          lambda a: edit_latest(a, price=1), lambda a: edit_latest(a, reason="participation")):
                with self.subTest(volume=final.bar.volume, alter=alter):
                    self.reject(changes, 114, alter)

    def test_missing_purchase_and_orphan_steps_fail_before_a_later_trade(self):
        changes = {112: observed(low=95, volume=1), 113: observed(volume=0), 114: observed(99)}
        self.reject(changes, 114, lambda a: a.held.receipts.clear())
        self.reject(changes, 114, lambda a: a.held.receipts.pop(0))

    def test_changed_raw_receipt_or_source_minute_cannot_support_a_retry(self):
        def revise(account, index, replacement):
            rows = list(account.session.rows[STOCK])
            rows[index] = replacement
            account.session.rows[STOCK] = tuple(rows)

        changes = {112: observed(low=95, volume=1), 113: observed(volume=0), 114: observed(99)}
        self.reject(changes, 111, partial(revise, index=111, replacement=observed(101)))
        for index, revised in ((111, observed(101)), (112, observed(100)),
                               (113, observed(volume=0, receipt=MINUTE)), (113, observed(95))):
            with self.subTest(index=index, revised=revised):
                self.reject(changes, 114, partial(revise, index=index, replacement=revised))

    def test_cannot_replace_sizing_print_or_completed_bars_while_holding(self):
        def revise(account, index, value):
            rows = list(account.session.rows[STOCK])
            rows[index] = value
            account.session.rows[STOCK] = tuple(rows)

        # A revision can contradict the original observation even if it
        # would have led to exactly the same decision and quantity.
        for index, value in ((105, observed(low=98)), (108, observed(high=112)), (108, None),
                             (109, observed(receipt=2)), (109, observed(receipt=True)),
                             (110, observed(101)), (110, observed(volume=0)), (110, None),
                             (110, observed()._replace(open_us=2)), (111, observed(receipt=True))):
            for end in ({112: observed(high=111)}, {i: observed(volume=0) for i in range(112, 150)}):
                with self.subTest(index=index, value=value, closed=bool(end[112].bar.volume)):
                    self.reject(end, 112, partial(revise, index=index, value=value))

    def test_late_completion_of_sizing_minute_cannot_supply_a_protective_touch(self):
        clean = simulate({112: observed(high=111)})
        pending = observed(low=88, high=180, volume=1, receipt=600 * MINUTE)
        # The print is observed at sizing. The rest of that minute belongs
        # to a time before purchase, even when its report arrives after exit.
        self.assertEqual(simulate({110: pending, 112: observed(high=111)}), clean)

    def test_cost_review_cannot_rewrite_opening_or_its_completed_history(self):
        for delay in (0, 1):
            for index, change in ((108, quote(low=99)), (109, quote(closed=1)),
                                  (110, quote(101)), (110, quote(opened=2))):
                with self.subTest(delay=delay, index=index, change=change):
                    panel = SimpleNamespace(fixed_fee=TICK, cost_bps=10, lots={A: 1})
                    rows = [quote() for _ in range(150)]
                    session = SimpleNamespace(start=START, signals={105: [setup(A)]}, rows={A: rows})

                    def revise(ticker, minute, price, quantity, *, index=index, change=change, rows=rows):
                        self.assertEqual((ticker, price), (A, 100 * TICK))
                        rows[index] = change
                        return {"reason": None}

                    with self.assertRaisesRegex(ValueError, "Changed"):
                        simulate_day(panel, session, 50_000 * TICK, ranking="technical", stress=1,
                                     delay=delay, reserve=10, veto=revise)

    def test_changed_sizing_evidence_fails_before_debit_or_rejection(self):
        execute = _Account.buy
        cases = ((106, observed(low=95)), (109, observed(receipt=10_000_001)), (110, observed(99)),
                 (110, observed()._replace(open_us=11_000_000)))
        for index, replacement in cases:
            for volume in (200_000, 1):
                with self.subTest(index=index, revised=replacement, volume=volume):
                    state = []

                    def alter(account, i, index=index, replacement=replacement, state=state):
                        bars = list(account.session.rows[STOCK])
                        bars[index] = replacement
                        account.session.rows[STOCK] = tuple(bars)
                        state.append((account, account.cash))
                        return execute(account, i)

                    with patch.object(_Account, "buy", alter), self.assertRaises(ValueError):
                        simulate({111: observed(volume=volume)})
                    (account, before), = state
                    self.assertEqual(account.cash, before)
                    self.assertFalse(account.buys)
                    self.assertFalse(any(step["kind"] == "buy" for step in account.events))

    def test_receipt_clock_must_correspond_to_the_observed_minute(self):
        receipt = _Account.receipt

        def backdated(account, i, minute):
            return START if i == 113 else receipt(account, i, minute)

        with patch.object(_Account, "receipt", backdated), self.assertRaises(ValueError):
            simulate({112: observed(low=95, volume=1), 113: observed(volume=0), 114: observed(94)})

    def test_simultaneous_reports_do_not_skip_any_intervening_trade_minutes(self):
        changes = {112: observed(low=95, volume=1, receipt=MINUTE + 1), 113: observed(volume=0),
                   114: observed(123), 115: observed(94)}
        day = simulate(changes)
        attempts = exits(day)
        self.assertEqual([event["minute"] for event in attempts], [112, 113, 114, 115])
        self.assertEqual(attempts[0]["received_at"], attempts[1]["received_at"])
        self.assertEqual((attempts[-1]["trigger"], attempts[-1]["price"]), ("stop", 94 * TICK))
        for offset in (-300, 60, 330, 540):
            local = START.astimezone(timezone(timedelta(minutes=offset)))
            self.assertEqual(simulate(changes, start=local), day)

    def test_only_held_symbol_quotes_support_the_active_purchase(self):
        panel = SimpleNamespace(fixed_fee=TICK, cost_bps=10, lots={A: 1, B: 1})
        rows = {ticker: [quote() for _ in range(150)] for ticker in panel.lots}
        rows[A][112] = quote(high=115)
        rows[B][122] = quote(low=94, volume=1)
        rows[B][123] = quote(volume=0)
        rows[B][124] = quote(94)
        session = SimpleNamespace(start=START, signals={105: [setup(A)], 115: [setup(B, 115)]}, rows=rows)
        run = partial(simulate_day, panel, session, 50_000 * TICK, ranking="technical", stress=2, delay=1,
                      reserve=10, retry_after_receipt=True)
        baseline = run()
        self.assertEqual([sale.ticker for sale in baseline.sales], [A, B])
        sell = _Account.sell

        def unrelated(account, i, used):
            if i == 124:
                rows[A][122] = quote(132)
            return sell(account, i, used)

        with patch.object(_Account, "sell", unrelated):
            self.assertEqual(run(), baseline)

    def test_an_earlier_late_report_must_still_delay_reusable_cash(self):
        changes = {112: observed(low=95, volume=1), 113: observed(volume=0, receipt=20 * MINUTE),
                   114: observed(102)}
        result = simulate(changes)
        self.assertEqual(result.sales[0].available, START + timedelta(minutes=134))
        self.reject(changes, 114, lambda a: setattr(a.held, "available", START))

    def test_new_terms_or_target_cannot_reprice_a_waiting_exit(self):
        changes = {112: observed(high=113, volume=1), 113: observed(120), 114: observed(125)}
        for alter in (lambda a: setattr(a.held, "candidate", a.held.candidate._replace(target=120 * TICK)),
                      lambda a: setattr(a, "retry_after_receipt", False),
                      lambda a: setattr(a.panel, "fixed_fee", TICK)):
            self.reject(changes, 113, alter)

    def test_later_retry_must_use_the_actual_next_open_and_its_own_clock(self):
        changes = {112: observed(low=95, volume=1), 113: observed(volume=0), 114: observed(93)}
        execute = _Account._sale_attempt
        for change in ("price", "trigger", "receipt", "date", "capacity", "source"):
            def alter(account, i, used, bar, received, trigger, price, source, *, change=change, **kwargs):
                if i == 114:
                    if change == "price":
                        price += 10 * TICK
                    elif change == "trigger":
                        trigger = "target"
                    elif change == "receipt":
                        received = START
                    elif change == "date":
                        i -= 1
                    elif change == "capacity":
                        used = -1
                    else:
                        source = "low"
                return execute(account, i, used, bar, received, trigger, price, source, **kwargs)

            with (self.subTest(change=change), patch.object(_Account, "_sale_attempt", alter),
                  self.assertRaises(ValueError)):
                simulate(changes)

    def test_missing_committed_retry_or_last_observation_is_never_a_clean_gap(self):
        changes = {112: observed(low=95, volume=1), 113: observed(volume=0), 114: observed(93)}
        execute = _Account._sale_attempt

        def skip_retry(account, i, *args, **kwargs):
            if i != 113:
                return execute(account, i, *args, **kwargs)

        with patch.object(_Account, "_sale_attempt", skip_retry), self.assertRaises(ValueError):
            simulate(changes)
        sell = _Account.sell

        def skip_last_mark(account, i, used):
            if i < 149:
                return sell(account, i, used)

        with patch.object(_Account, "sell", skip_last_mark), self.assertRaises(ValueError):
            simulate({i: observed(low=95, volume=1) for i in range(112, 150)})
