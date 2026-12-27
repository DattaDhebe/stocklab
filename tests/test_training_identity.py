"""Only the original, correctly priced sale can enter a later training cohort."""

import unittest
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab import horizon_recovery, horizon_replay, horizon_walk
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_walk import WalkForward
from tests.test_horizon_sale import action, bar, history, inputs
from tests.test_horizon_walk import FORECAST, VIEW


def cohort(data, *, capital=10000, recovery=False, retry=False):
    market, row, signal, days, ordinary, _, levels = inputs(data, capital=capital)
    terms = {"normal": ordinary, "doubled": _terms(market, None, capital, 2)}
    name = "swing" if len(days) == 15 else "positional"
    book = SimpleNamespace(_schedule=(199,), horizon_calendar_sessions=len(days) + 1,
                           _prior=.55, study_capital=capital)
    forecast = SimpleNamespace(probability=.6, horizons={name: FORECAST})
    audit = horizon_replay._Period(len(days), 1, recover_sales=recovery, retry_after_receipt=retry)
    audit.begin(signal)

    def record():
        horizon_replay._observe(market, 199, name, audit, [(1, row, forecast, levels)], terms, book, None, None)

    return audit, record, signal, days


class TrainingIdentityTests(unittest.TestCase):
    def test_mutation_after_execution_cannot_reach_either_fit_or_cost_comparison(self):
        data = history()
        bar(data, 15, close=101)
        simulate = horizon_replay.replay_sale

        def resize(sale):
            sale["planned_quantity"] = sale["quantity"] = sale["exit_quantity"] = 98
            sale["attempts"][-1]["required_shares"] = 98

        for key, change in (
            ("normal", lambda s: s.update(net_pnl=7777)),
            ("normal", lambda s: s.update(gross_return=.9)),
            ("doubled", lambda s: s.update(net_return=.8)),
            ("normal", lambda s: s.update(outlay=1)),
            ("normal", lambda s: s.update(entry=10)),
            ("doubled", resize),
            ("normal", lambda s: s.update(costs=0)),
            ("normal", lambda s: s.update(distributions=50)),
            ("normal", lambda s: s["buy_charges"].update(total=1.0)),
            ("normal", lambda s: s["sale_labels"]["economic"].update(net_return_pct=100.0)),
            ("normal", lambda s: s.update(entry_day=data["sessions"][199]["date"])),
            ("normal", lambda s: s.update(label_available_at=data["sessions"][-2]["decision"])),
            ("doubled", lambda s: s.update(label_available_at="2030-01-01T00:00:00Z")),
        ):
            audit, record, _, days = cohort(data)

            def replace(*args, key=key, change=change, **kwargs):
                sale = simulate(*args, **kwargs)
                if args[4].multiple == (1 if key == "normal" else 2):
                    change(sale)
                return sale

            with self.subTest(cost=key, change=change), patch.object(horizon_replay, "replay_sale", replace):
                with self.assertRaises(ValueError):
                    record()
                audit.begin(days[-1] + timedelta(days=1))
                self.assertEqual(audit.walk.fit.sales, 0)
                self.assertEqual(audit.walk.report()["mature_forecasts"], {})

    def test_swapped_or_repeated_cost_receipt_does_not_count_as_a_pair(self):
        data = history(90)
        audit, record, _, _ = cohort(data)
        simulate = horizon_replay.replay_sale
        original = []

        def repeat(*args, **kwargs):
            if args[4].multiple == 1:
                original.append(simulate(*args, **kwargs))
            return deepcopy(original[-1])

        with patch.object(horizon_replay, "replay_sale", repeat), self.assertRaises(ValueError):
            record()
        self.assertEqual(audit.walk.report()["mature_forecasts"], {})

    def test_compact_explicit_signal_and_coverage_cannot_override_the_decision(self):
        day, terminal = inputs(history())[2:4]
        for modified in (dict(VIEW, coverage={"complete": "false"}),
                         dict(VIEW, coverage={"complete": True, "first_gap": str(terminal[3])}),
                         dict(VIEW, normal=dict(VIEW["normal"], signal_date="2022-01-01")),
                         dict(VIEW, normal=dict(VIEW["normal"], signal_date=str(day),
                                                day=str(terminal[-1] + timedelta(days=1)))),
                         dict(VIEW, normal=dict(VIEW["normal"], ticker="XNAS:007", issuer="CITY"),
                              doubled=dict(VIEW["doubled"], ticker="XNAS:7", issuer="CITY")),
                         dict(VIEW, doubled=dict(VIEW["doubled"], status="unfilled"))):
            walk = WalkForward()
            walk.begin(day)
            decision = walk.project(.6, .55, FORECAST)
            with self.subTest(view=modified):
                with self.assertRaises(ValueError):
                    walk.record(decision, terminal[-1], modified)
                walk.begin(terminal[-1] + timedelta(days=1))
                self.assertEqual(walk.fit.sales, 0)

    def test_recovery_disallows_changed_late_clock_on_a_sale_before_a_gap(self):
        data = history()
        bar(data, 1, high=109)
        del data["bars"][2 * 205]
        audit, record, _, _ = cohort(data, recovery=True)
        interrupt = horizon_recovery.interrupt

        def delayed(*args, **kwargs):
            prefix = interrupt(*args, **kwargs)
            prefix["normal"]["label_available_at"] = "2030-01-01T00:00:00Z"
            return prefix

        with patch.object(horizon_recovery, "interrupt", delayed), self.assertRaises(ValueError):
            record()
        self.assertEqual(audit.recovery.walk.report()["mature_forecasts"], {})

    def test_valid_terminal_label_cannot_replace_a_missing_before_gap_receipt(self):
        data = history()
        bar(data, 1, high=109, received_at=data["sessions"][206]["close"])
        del data["bars"][2 * 205]
        audit, record, _, _ = cohort(data, recovery=True)
        interrupt = horizon_recovery.interrupt

        def replace(*args, **kwargs):
            prefix = interrupt(*args, **kwargs)
            self.assertEqual(prefix["normal"]["reason"], "late_price_receipt")
            prefix["normal"] = args[-1]["normal"]
            self.assertEqual(prefix["normal"]["status"], "completed")
            return prefix

        with patch.object(horizon_recovery, "interrupt", replace), self.assertRaises(ValueError):
            record()
        self.assertEqual(audit.recovery.walk.report()["mature_forecasts"], {})

    def test_two_quiet_ninety_session_checks_share_the_original_and_expanded_pass(self):
        audit, record, _, days = cohort(history(90), recovery=True)
        examined = []

        class Count(horizon_walk._Position):
            def session(self, previous, day, *args, **kwargs):
                examined.append((self.terms.multiple, day))
                return super().session(previous, day, *args, **kwargs)

        with patch.object(horizon_walk, "_Position", Count):
            record()
        self.assertEqual(examined, [(cost, day) for cost in (1, 2) for day in (days[0], days[-1])])
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 1)
        self.assertEqual(audit.recovery.walk.fit.sales, 1)

    def test_recovery_uses_the_explicit_issuer_interval_before_reassignment(self):
        data = history()
        bar(data, 2, high=108)
        listing = data["listings"][0]
        listing["through"] = data["sessions"][203]["date"]
        changed = data["sessions"][204]
        replacement = dict(listing, issuer="NEXT", known_at=changed["open"],
                           through=data["sessions"][-1]["date"])
        replacement["from"] = changed["date"]
        data["listings"].append(replacement)
        for item in data["bars"][408::2]:
            item["issuer"] = "NEXT"
        audit, record, _, days = cohort(data, recovery=True)
        record()
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 0)
        self.assertEqual(audit.recovery.walk.fit.sales, 1)

    def test_different_sizes_can_resolve_on_different_days_and_only_ordinary_trains(self):
        data = history()
        # The ordinary 100-share buyer has only 98 shares of exit capacity on
        # day one. Doubled costs fit 99 shares and leave 99 to sell at target.
        bar(data, 1, high=109, volume=19800)
        bar(data, 2, open=94, low=93)
        audit, record, _, days = cohort(data, capital=10020, retry=True)
        record()
        result = audit.details[0]["original"]
        self.assertEqual((result["normal"]["quantity"], result["doubled"]["quantity"]), (100, 99))
        self.assertEqual((result["normal"]["reason"], result["doubled"]["reason"]), ("target_retry", "target"))
        self.assertFalse(result["normal"]["win"])
        self.assertTrue(result["doubled"]["win"])
        audit.begin(days[-1])
        self.assertEqual(audit.walk.fit.sales, 0)
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 1)

    def test_dividend_can_win_without_a_price_rise_after_a_split(self):
        data = history(90, unit_scale=.01, lot_size=10)
        bar(data, 0, volume=10500)
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=50, low=49, high=51, close=50)
        paid = data["sessions"][-1]
        action(data, 3, kind="dividend", amount=5, pay_date=paid["date"], settled_at=paid["close"])
        bar(data, 3, open=45, low=44, high=49, close=47)
        audit, record, _, days = cohort(data)
        record()
        sale = audit.details[0]["original"]["normal"]
        self.assertEqual((sale["quantity"], sale["exit_quantity"]), (100, 200))
        self.assertEqual((sale["sale_rise"], sale["win"]), (False, True))
        audit.begin(days[-1] + timedelta(days=1))
        self.assertEqual(audit.walk.fit.sales, 1)
