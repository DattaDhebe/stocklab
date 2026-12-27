"""Hand-calculated scenarios isolate execution from the signal model."""

import json
import unittest
from datetime import date, timedelta
from decimal import Inexact, localcontext

from stock_pick_lab.data import Bar
from stock_pick_lab.replay import _path, backtest
from stock_pick_lab.research import LOOKBACK


class Tape:
    def __init__(self, future, names=("NSE:A",), benchmark=None):
        self.sessions = tuple(date(2020, 1, 1) + timedelta(days=i)
                              for i in range(LOOKBACK + future))
        self.calls = []
        self.names = names
        self.benchmark = benchmark
        self.series = {name: {} for name in names}
        if benchmark:
            self.series[benchmark] = {}
        for name in self.series:
            for day in range(future):
                self.bar(day, name)

    def bar(self, n, name="NSE:A", opening=100, high=101, low=99, close=100, volume=100):
        day = self.sessions[LOOKBACK + n]
        self.series[name][day] = Bar(day, *name.split(":"), opening, high, low, close, volume)

    def candidates(self, index):
        self.calls.append(index)
        return [{"ticker": name, "status": "WATCH", "stop": 90, "target": 120, "close": 98}
                for name in self.names]


class ReplayTest(unittest.TestCase):
    def test_small_gain_loss_and_exact_fee_tie_are_distinct(self):
        tape = Tape(3)
        for i, close in enumerate((100.10000000001, 100.1, 100.09999999999)):
            tape.bar(i, close=close)
        with localcontext() as context:
            context.prec = 4
            context.traps[Inexact] = True
            result = backtest(tape, 1, 1, 10)
            self.assertEqual(context.prec, 4)
        for arm in ("picks", "watch_pool"):
            self.assertEqual(result[arm]["resolved_trades"], 3)
            self.assertEqual(result[arm]["wins"], 1)
            self.assertEqual(result[arm]["profit_factor"], 1)
        self.assertEqual([row["net_return"] for row in result["recent_picks"]], [1e-13, 0, -1e-13])

    def test_fractional_basis_points_are_converted_before_float_division(self):
        tape = Tape(1, benchmark="INDEX:X")
        for ticker in tape.series:
            tape.bar(0, name=ticker, close=100.003)
        result = backtest(tape, 1, 1, .3)
        self.assertEqual(result["picks"]["wins"], 0)
        self.assertIsNone(result["picks"]["profit_factor"])
        self.assertEqual(result["picks"]["total_return_pct"], 0)
        self.assertEqual(result["benchmark"]["total_return_pct"], 0)
        self.assertEqual(result["recent_picks"][0]["net_return"], 0)

    def test_nonfinite_window_never_turns_into_loss_or_disappears_after_a_gap(self):
        for bad in (float("nan"), float("-inf"), float("inf")):
            for windows in ([bad], [None, bad], [-1., bad]):
                with self.subTest(windows=windows), self.assertRaises(ValueError):
                    _path(windows)
        self.assertIsNone(_path([.25, None, .5])["total_return_pct"])
        self.assertEqual(_path([.25, -1.])["max_drawdown_pct"], 100)

    def test_fee_below_reportable_return_range_never_becomes_breakeven(self):
        with self.assertRaisesRegex(ValueError, "numeric range"):
            backtest(Tape(1), 1, 1, cost_bps=5e-324)

    def test_partial_signal_coverage_does_not_erase_a_valid_pick(self):
        tape = Tape(5)
        original = tape.candidates
        tape.candidates = lambda i: [*original(i), {"status": "NO_TRADE", "reasons": ["history_gap"]}]
        result = backtest(tape)
        self.assertEqual(result["decision_coverage"]["dates_with_picks_and_gaps"], 1)
        self.assertEqual(result["decision_coverage"]["dates_by_reason"], {"history_gap": 1})
        self.assertEqual(result["picks"]["outcomes"], {"time": 1})

    def test_next_open_time_exit_costs_no_overlap_and_unused_tail(self):
        tape = Tape(5)
        tape.bar(0, opening=105, high=106, close=103)
        tape.bar(1, close=115.5, high=116)
        tape.bar(3, close=92, low=91)
        result = backtest(tape, limit=1, horizon=2, cost_bps=20)
        self.assertEqual(tape.calls, [LOOKBACK - 1, LOOKBACK + 1])
        self.assertEqual(result["unused_sessions_after_warmup"], 1)
        self.assertEqual(result["picks"]["outcomes"], {"time": 2})
        self.assertEqual(result["picks"]["mean_trade_net_pct"], 0.8)
        self.assertAlmostEqual(result["picks"]["total_return_pct"], 100 * (1.098 * 0.918 - 1))
        self.assertEqual(result["picks"]["max_drawdown_pct"], 8.2)
        self.assertEqual(result["picks"]["hit_rate_pct"], 50)
        self.assertEqual(result["picks"]["wilson_95_pct"], [9.4531, 90.5469])
        self.assertAlmostEqual(result["picks"]["profit_factor"], 9.8 / 8.2, places=5)
        self.assertIsNone(result["vs_benchmark"])
        json.dumps(result, allow_nan=False)

    def test_stops_gaps_and_ambiguous_daily_range(self):
        cases = [
            ((100, 122, 87, 110), "both_stop_first", -10),
            ((100, 120, 99, 120), "target", 20),
            ((100, 100, 90, 95), "stop", -10),
            ((80, 125, 75, 100), "gap_stop", -20),
            ((130, 135, 85, 105), "gap_target", 30),
        ]
        for values, reason, net in cases:
            with self.subTest(reason=reason):
                tape = Tape(2)
                tape.bar(1, "NSE:A", *values)
                result = backtest(tape, 1, 2, 0)
                self.assertEqual(result["picks"]["outcomes"], {reason: 1})
                self.assertEqual(result["picks"]["total_return_pct"], net)

    def test_outside_entry_stays_cash_no_substitute(self):
        tape = Tape(2, ("NSE:A", "BSE:A"))
        tape.bar(0, opening=90, low=90)
        tape.bar(1, "BSE:A", high=121)
        result = backtest(tape, 1, 2, 30)
        self.assertEqual(result["picks"]["skips"], 1)
        self.assertEqual(result["picks"]["total_return_pct"], 0)
        self.assertEqual(result["watch_pool"]["total_return_pct"], 9.85)
        self.assertEqual(result["vs_watch_pool"]["mean_excess_pp"], -9.85)
        self.assertIsNone(result["picks"]["hit_rate_pct"])
        self.assertIsNone(result["picks"]["wilson_95_pct"])

    def test_unfilled_slots_and_matched_index(self):
        tape = Tape(1, benchmark="INDEX:X")
        tape.bar(0, low=80)
        tape.bar(0, "INDEX:X", high=103, close=102, volume=0)
        result = backtest(tape, 2, 1, 0)
        self.assertEqual(result["picks"]["max_drawdown_pct"], 5)
        self.assertEqual(result["picks"]["mean_trade_net_pct"], -10)
        self.assertEqual(result["vs_watch_pool"]["mean_excess_pp"], 0)
        self.assertEqual(result["vs_benchmark"]["mean_excess_pp"], -7)
        self.assertEqual(result["benchmark"]["total_return_pct"], 2)

    def test_excludes_rejected_names_and_keeps_rank_order(self):
        tape = Tape(1, ("NSE:A", "NSE:B", "NSE:C"))
        candidates = tape.candidates(LOOKBACK - 1)
        candidates[0]["status"] = "NO_TRADE"
        tape.candidates = lambda _: candidates
        tape.bar(0, "NSE:B", close=94, low=93)
        tape.bar(0, "NSE:C", close=114, high=115)
        result = backtest(tape, 1, 1, 0)
        self.assertEqual(result["recent_picks"][0]["ticker"], "NSE:B")
        self.assertEqual(result["picks"]["total_return_pct"], -6)
        self.assertEqual(result["watch_pool"]["signals"], 2)
        self.assertEqual(result["watch_pool"]["total_return_pct"], 4)
        self.assertEqual(result["vs_watch_pool"]["mean_excess_pp"], -10)

    def test_incomplete_data_suppresses_totals(self):
        tape = Tape(4, ("NSE:A", "NSE:B"), benchmark="INDEX:X")
        del tape.series["NSE:A"][tape.sessions[-3]]
        del tape.series["INDEX:X"][tape.sessions[-1]]
        result = backtest(tape, 1, 2, 0)
        self.assertEqual(result["picks"]["unresolved"], 1)
        self.assertEqual(result["picks"]["resolved_trades"], 1)
        self.assertEqual(result["picks"]["wins"], 0)
        self.assertIsNone(result["picks"]["total_return_pct"])
        self.assertIsNone(result["watch_pool"]["max_drawdown_pct"])
        self.assertEqual(result["vs_watch_pool"]["matched_windows"], 1)
        self.assertEqual(result["vs_benchmark"]["matched_windows"], 0)
        self.assertIsNone(result["vs_benchmark"]["mean_excess_pp"])

    def test_do_not_require_data_after_exit(self):
        tape = Tape(2, ("NSE:A", "NSE:B"))
        tape.bar(0, high=120)
        tape.bar(1, volume=0)
        tape.bar(1, "NSE:B", volume=0)
        result = backtest(tape, 1, 2, 0)
        self.assertEqual(result["picks"]["total_return_pct"], 20)
        self.assertIsNone(result["watch_pool"]["total_return_pct"])
        self.assertEqual(result["watch_pool"]["unresolved"], 1)

    def test_no_signals_no_windows_and_bounded_output(self):
        empty = backtest(Tape(5, ()))
        self.assertEqual(empty["windows_without_watch"], 1)
        self.assertEqual(empty["picks"]["total_return_pct"], 0)
        partial = backtest(Tape(4))
        self.assertEqual(partial["windows"], 0)
        self.assertIsNone(partial["picks"]["total_return_pct"])
        result = backtest(Tape(12), 1, 1, 0)
        self.assertEqual(result["picks"]["resolved_trades"], 12)
        self.assertEqual(len(result["recent_picks"]), 5)

    def test_bounds(self):
        for key, values in {"limit": (True, 1.0, 0, 51), "horizon": (0, 253, 5.0),
                            "cost_bps": (-1, 1001, float("nan"), float("inf"), False)}.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    backtest(Tape(1), **{key: value})
