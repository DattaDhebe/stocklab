"""Damaged in-memory observations after parsing a valid synthetic manifest."""

import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import patch

from stock_pick_lab.economics import _Fill
from stock_pick_lab.horizon_coverage import coverage
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.market_conditions import _breadth
from stock_pick_lab.peer_context import peer_context
from stock_pick_lab.sale_integrity import check_incomplete
from stock_pick_lab.shortlist import (
    _check_direction,
    _direction,
    audit_shortlists,
    freeze_shortlists,
)
from tests import test_peer_context as peers
from tests.test_horizon_sale import action, bar, history, inputs

INVALID = (True, False, -1, 10**18, 100000.0, 50000.5, float("nan"), "100000", None)


class RawOutcomesTest(unittest.TestCase):
    def test_holding_gaps_precede_entry_capacity_and_exit_decisions(self):
        for n in (15, 90):
            args = inputs(history(n))
            view, row, signal, period = args[:4]
            bars = view.series[row["ticker"]]
            for day in (period[0], period[3], period[-1]):
                original = bars[day]
                for value in INVALID:
                    with self.subTest(n=n, day=day, volume=value):
                        bars[day] = replace(original, volume=value)
                        sale = replay_sale(*args)
                        self.assertEqual((sale["status"], sale["reason"], sale["day"]),
                                         ("unresolved", "invalid_volume", str(day)))
                        self.assertEqual(sale["quantity"], 0 if day == period[0] else 99)
                        self.assertIsNone(sale["win"])
                        self.assertIsNone(sale["label_available_at"])
                        check_incomplete(sale)
                        self.assertEqual(coverage(view, row, signal, period),
                                         {"complete": False, "reason": "invalid_volume", "first_gap": str(day)})
                bars[day] = original

    def test_opening_refusal_does_not_depend_on_end_of_day_volume(self):
        data = history()
        bar(data, 1, open=101)
        args = inputs(data)
        view, row, signal, period = args[:4]
        bars = view.series[row["ticker"]]
        expected = replay_sale(*args)
        self.assertEqual((expected["status"], expected["reason"]), ("unfilled", "open_gap"))
        bars[period[0]] = replace(bars[period[0]], volume=0.5)
        self.assertEqual(replay_sale(*args), expected)
        self.assertEqual(coverage(view, row, signal, period)["reason"], "invalid_volume")

    def test_invalid_volume_fill_cannot_carry_a_known_direction(self):
        fill = _Fill("XNAS:EXAMPLE", "unresolved", "invalid_volume", date(2025, 1, 6))
        _check_direction("unknown", fill)
        for state in ("rise", "flat", "fall", "unfilled"):
            with self.subTest(state=state), self.assertRaises(ValueError):
                _check_direction(state, fill)

    def test_early_stop_stands_but_later_gap_counts_against_full_window(self):
        data = history()
        bar(data, 1, low=90)
        args = inputs(data)
        view, row, signal, period = args[:4]
        bars = view.series[row["ticker"]]
        bars[period[3]] = replace(bars[period[3]], volume=True)
        self.assertEqual(replay_sale(*args)["reason"], "stop")
        self.assertEqual(coverage(view, row, signal, period)["first_gap"], str(period[3]))
        scores = {row["ticker"]: .75}
        reservation = {"probabilities": scores, "shortlists": freeze_shortlists([row], scores)}
        # Simulate the damaged observation on the rebuilt audit view.
        with patch.object(view, "reproject", return_value=view):
            report = audit_shortlists(view, {signal: reservation})["all"]
        for case in ("normal", "doubled"):
            self.assertEqual(report["economics"][case]["calls"]["losses"], 1)
            for arm in ("scored", "calls"):
                scores = report["direction"][case][arm]
                self.assertEqual((scores["scored"], scores["known"], scores["unknown"]), (1, 0, 1))
                self.assertIsNone(scores["accuracy"])
                self.assertEqual(scores["accuracy_bounds"], [0, 1])

    def test_raw_volume_bounds_and_inactivity_are_distinct(self):
        args = inputs(history())
        view, row, signal, period, terms = args[:5]
        bars = view.series[row["ticker"]]
        for value in (*INVALID, 0, 10**18 - 1):
            with self.subTest(volume=value):
                bars[period[0]] = replace(bars[period[0]], volume=value)
                state = _direction(view, row, signal, period[:5], terms)
                self.assertEqual(state, "fall" if value == 10**18 - 1 else "unknown")
        bars[period[0]] = replace(bars[period[0]], volume=0)
        self.assertTrue(coverage(view, row, signal, period)["complete"])
        self.assertEqual(replay_sale(*args)["reason"], "entry_locked_or_limited")

    def test_split_adjusted_fraction_does_not_invalidate_raw_execution(self):
        data = history()
        action(data, 2, kind="split", numerator=1, denominator=3)
        bar(data, 2, open=300, high=324, low=299, close=315)
        args = inputs(data)
        view, row, signal, period = args[:4]
        adjusted = view.signal_series(len(view.sessions) - 1)[row["ticker"]]
        self.assertEqual(adjusted[period[0]].volume, 100000 / 3)
        self.assertTrue(coverage(view, row, signal, period)["complete"])
        sale = replay_sale(*args)
        self.assertEqual((sale["reason"], sale["quantity"], sale["exit_quantity"]), ("target", 99, 33))

    def test_raw_peer_and_breadth_gaps_remain_in_the_population(self):
        market = peers.history(peers.panel(3))
        prefix = market.at(252)
        raw = prefix.raw_bars
        for value in INVALID:
            with self.subTest(volume=value):
                volumes = {peers.key(0): value, peers.key(1): 0, peers.key(2): 10**18 - 1}
                prefix.raw_bars = [replace(b, volume=volumes[b.key]) if b.date == prefix.sessions[5] else b
                                   for b in raw]
                report = peer_context(market, 253, peers.targets(0, 1, 2))
                self.assertEqual(report["eligible"], 1)
                self.assertEqual(report["exclusions"], {"history_gap": 1, "inactive_session": 1})
                self.assertEqual(report["listings"][peers.key(0)]["reason"], "history_gap")
                counts = _breadth(prefix)
                self.assertEqual((counts["population"], counts["measured"]), (3, 1))
                self.assertEqual(counts["excluded"], report["exclusions"])
