"""Only the evidence at an identical terminal clock may be shared across horizons."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

from stock_pick_lab import horizon_replay as replay
from stock_pick_lab.history import ForecastHistory, _Forecast, _stamp
from stock_pick_lab.study import _calendar_rows
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture
from tests.test_horizon_coverage import market
from tests.test_horizon_walk import FORECAST

TICKER = "XNAS:007.A"


def book(tape, schedule=(255, 330), *, empty=(), missing=(), issuer="CITY", ticker=TICKER):
    """Bind synthetic, already-frozen offers to the actual calendar and input stamp."""
    forecast = _Forecast(issuer, "WATCH", .53, None, None, None, 1, None, 1,
                         {name: dict(FORECAST) for name in ("swing", "positional")})
    records = {i: (_digest(i), {} if i in empty else {ticker: forecast})
               for i in schedule if i not in missing}
    base = tape.at(schedule[0] - 1).market(selector=tape.selector)
    span = len(tape.evidence._source.calendar) - schedule[0]
    return ForecastHistory(
        study_id="1" * 64, model_id="2" * 64, _prior=.5, study_capital=100000,
        _market=_stamp(tape), _schedule=schedule, _records=records, current_signal=None,
        profit_reference=None, joint_policy=None, horizon_models_id="3" * 64,
        planned_dates=len(schedule), open_dates=(), horizon_calendar_sessions=span,
        planned_indexes=schedule, horizon_calendar_id=_digest(_calendar_rows(base, span)),
        _calendar="{}", _receipts={}, _inventory=None,
    )


class ReplayReadsTests(unittest.TestCase):
    def test_one_projection_per_shared_end_with_separate_sales_costs_and_benchmarks(self):
        tape = market(fixture(count=425))
        history = book(tape)
        with patch.object(replay, "window_views", wraps=replay.window_views) as projections, \
                patch.object(replay, "replay_sale", wraps=replay.replay_sale) as sales:
            report = replay.replay_horizons(tape, history)
        swing = report["swing"]["details"][1]
        long = report["positional"]["details"][0]
        self.assertEqual(long["end_date"], swing["end_date"])
        self.assertNotEqual(long["signal_date"], swing["signal_date"])
        self.assertEqual(sales.call_count, 4 * 2 * 2)  # four windows, two vintages, two costs
        for vintage in ("original", "latest"):
            self.assertNotEqual(long[vintage]["benchmark"], swing[vintage]["benchmark"])
            for cost in ("normal", "doubled"):
                self.assertEqual(long[vintage][cost]["reason"], "target")
                self.assertEqual(swing[vintage][cost]["reason"], "time")
            self.assertNotEqual(swing[vintage]["normal"]["net_pnl"], swing[vintage]["doubled"]["net_pnl"])
        self.assertEqual(sorted(i + n for (_, i, n), _ in projections.call_args_list), [270, 345, 420])

    def test_late_conflict_affects_both_latest_windows_but_only_one_sale(self):
        data = fixture(count=346)
        cutoff = datetime.fromisoformat(data["sessions"][-1]["decision"])
        after = cutoff + timedelta(microseconds=1)
        data["bars"].append(dict(data["bars"][2 * 331], volume=1, received_at=after.isoformat()))
        tape = market(data, cutoff)
        early = replay.replay_horizons(tape, book(tape))
        late = market(data, after)
        with self.assertRaisesRegex(ValueError, "different market or cutoff"):
            replay.replay_horizons(late, book(tape))
        changed = replay.replay_horizons(late, book(late))
        for name, index in (("swing", 1), ("positional", 0)):
            base = early[name]["details"][index]
            current = changed[name]["details"][index]
            self.assertEqual(base["original"], current["original"])
            self.assertEqual(base["latest"], current["original"])
            self.assertTrue(current["original"]["coverage"]["complete"])
            self.assertEqual(current["latest"]["coverage"]["first_gap"], data["sessions"][331]["date"])
            self.assertEqual(current["latest"]["normal"]["status"],
                             "unresolved" if name == "swing" else "completed")
            self.assertEqual(changed[name]["coverage_lost"], 1)
        self.assertEqual(early, replay.replay_horizons(tape, book(tape)))

    def test_another_issuer_and_mismatched_record_cannot_borrow_an_earlier_grade(self):
        data = fixture(count=346)
        data["listings"].append(dict(data["listings"][0], issuer="SEA", ticker="XNAS:SEA"))
        data["bars"].extend(dict(b, issuer="SEA", ticker="XNAS:SEA") for b in data["bars"][::2])
        last = data["sessions"][-1]["decision"]
        data["bars"].append(dict(data["bars"][-2], issuer="OTHER", received_at=last))
        tape = market(data)
        original = book(tape)
        fresh = book(tape, ticker="XNAS:SEA", issuer="SEA")
        rows = {255: original._records[255], 330: fresh._records[330]}
        report = replay.replay_horizons(tape, replace(original, _records=rows))
        self.assertTrue(report["positional"]["details"][0]["original"]["coverage"]["complete"])
        other = report["swing"]["details"][1]
        self.assertEqual(other["issuer"], "SEA")
        self.assertEqual(other["original"]["coverage"]["first_gap"], data["sessions"][-2]["date"])
        with self.assertRaisesRegex(ValueError, "issuer"):
            replay.replay_horizons(tape, book(tape, issuer="SEA"))

    def test_sparse_signal_order_matches_independent_reads_and_same_day_labels_stay_sealed(self):
        tape = market(fixture(count=445))
        schedule = (255, 256, 270, 271, 296, 330, 331, 345, 346, 350, 435)
        history = book(tape, schedule, missing=(256,), empty=(296,))

        class Index:
            def __init__(self):
                self.calls = []

            def record(self, name, day, items):
                self.calls.append((day, name))

        index = Index()
        options = {"positive_feedback": True, "peer_momentum": True, "retry_after_receipt": True}
        control = replay.replay_horizons(tape, history, _feedback_index=index, **options)
        self.assertEqual(index.calls, [(tape.sessions[i].isoformat(), name)
                                       for i in schedule if i != 256 for name in ("swing", "positional")])
        result = replay.replay_horizons(tape, history, **options)
        self.assertEqual(control, result)
        for name, terminal in (("swing", 270), ("positional", 345)):
            signals = {item["signal_date"]: item["walk_forward"] for item in result[name]["details"]}
            self.assertEqual(signals[tape.sessions[terminal].isoformat()]["training_sales"], 0)
            released = signals[tape.sessions[terminal + 1].isoformat()]
            self.assertEqual(released["training_sales"], 1)
            self.assertEqual(released["training_through"], tape.sessions[terminal].isoformat())

    def test_read_scope_and_signal_retention_are_bounded_even_on_a_dense_schedule(self):
        schedule = tuple(range(255, 2255))
        awaiting = set()
        walked = {"swing": [], "positional": []}
        for group in replay._cohorts(schedule, independent=False):
            self.assertEqual(len({i + replay._PERIODS[name] for i, name in group}), 1)
            for i, name in group:
                walked[name].append(i)
                if name == "swing":
                    awaiting.add(i)
                else:
                    awaiting.remove(i)
                self.assertLessEqual(len(awaiting), 75)
        self.assertFalse(awaiting)
        self.assertEqual(walked["swing"], list(schedule))
        self.assertEqual(walked["positional"], list(schedule))

        tape = market(fixture(count=360))
        read = replay._reader(tape)
        long, original, latest = read(255, 90)
        short, first, last = read(330, 15)
        self.assertIs(first, original)
        self.assertIs(last, latest)
        self.assertEqual(short, long[-15:])
        for i, length in ((329, 15), (331, 15), (340, 5), (344, True), (330, 15.0)):
            with self.subTest(i=i, length=length), self.assertRaises(ValueError):
                read(i, length)
        malformed = replace(book(tape), _schedule=(255, 255, 330))
        with self.assertRaisesRegex(ValueError, "increase"):
            replay.replay_horizons(tape, malformed)
