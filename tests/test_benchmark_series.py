"""Plot inputs come from the same scheduled observations as the headline reports."""

import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from stock_pick_lab import economics, replay
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_economics import Tape as EconomicTape
from tests.test_evidence import fixture
from tests.test_replay import Tape as CsvTape


class BenchmarkSeriesTests(unittest.TestCase):
    def assert_path(self, returns, headline):
        wealth = peak = 1.
        drawdown = 0.
        for change in returns:
            if change is None:
                break
            self.assertIs(type(change), float)
            wealth *= max(0., 1 + change)
            peak = max(wealth, peak)
            drawdown = max(drawdown, 1 - wealth / peak)
        complete = returns and None not in returns
        self.assertEqual(headline["complete_windows"], len(returns) - returns.count(None))
        self.assertEqual(headline["total_return_pct"], round(100 * (wealth - 1), 6) if complete else None)
        self.assertEqual(headline["max_drawdown_pct"], round(100 * drawdown, 6) if complete else None)

    def test_csv_slot_fraction_custom_horizon_and_unchanged_grading(self):
        tape = CsvTape(7, ("NSE:A", "NSE:B"), benchmark="INDEX:X")
        tape.bar(1, high=115, close=110)
        tape.bar(3, low=85)
        tape.bar(5, "INDEX:X", high=104, close=103)
        default = replay.backtest(tape, limit=1, horizon=2, cost_bps=20)
        self.assertNotIn("series", default)
        tape.calls.clear()
        with patch.object(replay, "_trade", wraps=replay._trade) as trades:
            result = replay.backtest(tape, 1, 2, 20, include_series=True)
        self.assertEqual(trades.call_count, 6)
        self.assertEqual(tape.calls, [199, 201, 203])
        series = result.pop("series")
        self.assertEqual(result, default)
        self.assertEqual(series.keys(), {"start", "dates", "normal"})
        self.assertEqual(series["start"], result["first_signal"])
        self.assertEqual(series["dates"], [tape.sessions[i].isoformat() for i in (201, 203, 205)])
        normal = series["normal"]
        self.assertEqual(normal["top_1"], [.098, -.102, -.002])
        self.assertEqual(normal["benchmark"], [-.002, -.002, .028])
        for key, headline in (("top_1", "picks"), ("eligible_pool", "watch_pool"), ("benchmark", "benchmark")):
            self.assert_path(normal[key], result[headline])

    def test_normal_and_stressed_independent_slots_match_existing_totals(self):
        tape = EconomicTape(n=16, names=("A", "B", "C", "D"))
        tape.edit(1, low=90)
        tape.edit(10, "XNAS:B", close=110, high=112)
        tape.edit(15, "INDEX:M", close=105, high=107)
        with patch.object(economics, "_fill", wraps=economics._fill) as fills:
            default = economics.compare_strategies(tape)
            expected = fills.call_count
            fills.reset_mock()
            result = economics.compare_strategies(tape, include_series=True)
            self.assertEqual(fills.call_count, expected)
        self.assertNotIn("series", default)
        series = result.pop("series")
        self.assertEqual(result, default)
        json.dumps(series, allow_nan=False)
        self.assertEqual(series["start"], default["first_signal"])
        self.assertEqual(series["dates"], [tape.sessions[i].isoformat() for i in (204, 209, 214)])
        for cost in ("normal", "doubled"):
            self.assertEqual(series[cost].keys(), {"top_3", "eligible_pool", "trend_3", "random_3", "benchmark"})
            for name, returns in series[cost].items():
                self.assertEqual(len(returns), result["windows"])
                self.assert_path(returns, result[cost][name])
        self.assertLess(series["doubled"]["benchmark"][2], series["normal"]["benchmark"][2])
        self.assertNotEqual(series["normal"]["top_3"], series["normal"]["eligible_pool"])

    def test_unresolved_slots_and_missing_benchmark_stay_in_place(self):
        for engine, maker in ((replay.backtest, CsvTape), (economics.compare_strategies, EconomicTape)):
            with self.subTest(engine=engine):
                tape = maker(15, benchmark="INDEX:X") if maker is CsvTape else maker(n=15)
                del tape.series[tape.benchmark][tape.sessions[209]]
                ticker = "NSE:A" if maker is CsvTape else "XNAS:A"
                del tape.series[ticker][tape.sessions[206]]
                result = engine(tape, include_series=True)
                series = result["series"]
                self.assertEqual(len(series["dates"]), 3)
                for returns in series["normal"].values():
                    self.assertEqual([change is None for change in returns], [False, True, False])
                for returns in series.get("doubled", {}).values():
                    self.assertEqual([change is None for change in returns], [False, True, False])

    def test_evidence_uses_full_lookback_and_fifth_decision_clock(self):
        data = fixture("XLON", "Europe/London", "GBP", unit_scale=.01, count=263)
        session = data["sessions"][-1]
        as_of = date.fromisoformat(session["date"])
        cutoff = datetime.fromisoformat(session["decision"]) - timedelta(seconds=1)
        for when, ends in ((cutoff, [257]), (None, [257, 262])):
            market = Evidence(_Manifest(data), as_of, when).market(selector="full")
            result = economics.compare_strategies(market, include_series=True)
            series = result["series"]
            self.assertEqual(series["start"], data["sessions"][252]["date"])
            self.assertEqual(series["dates"], [data["sessions"][i]["date"] for i in ends])
            self.assertEqual(series["dates"][-1], result["last_window_end"])

    def test_no_benchmark_and_no_complete_window_are_distinct(self):
        for engine, tape in ((replay.backtest, CsvTape(4, benchmark="INDEX:X")),
                             (economics.compare_strategies, EconomicTape(n=4))):
            with self.subTest(engine=engine):
                empty = engine(tape, include_series=True)["series"]
                self.assertIsNone(empty["start"])
                self.assertEqual(empty["dates"], [])
                self.assertEqual(empty["normal"]["benchmark"], [])
                tape.benchmark = None
                series = engine(tape, include_series=True)["series"]
                self.assertIsNone(series["normal"]["benchmark"])
                self.assertEqual(series["normal"]["top_3"], [])
                with self.assertRaises(ValueError):
                    engine(tape, include_series=1)
