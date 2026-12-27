"""Only complete, elapsed price paths can enter the historical diagnostic."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run


class HistoricalHorizonTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cli = parser()

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def create(self, mode="horizon-replay"):
        self.demo = self.invoke("demo", "--market", "us", "--format", mode, "--output", str(self.root / "demo"))
        self.book = Path(self.demo["book"])
        self.evidence = Path(self.demo["evidence"])
        self.inputs = ["--book", str(self.book), "--study-id", self.demo["study_id"],
                       "--selector", "full", "--evidence", str(self.evidence)]

    def replay(self, *args, day=None):
        return self.invoke("replay-horizons", *self.inputs, "--as-of", day or self.demo["as_of"], *args)

    def test_fixed_index_fees_use_the_whole_independent_budget(self):
        from stock_pick_lab.horizon_replay import _benchmark_terms
        from tests.test_horizon_sale import history, inputs

        fee = {"name": "ticket", "increment": .01, "fixed": 5}
        data = history(cost_bps=0, charges={"version": 1, "buy": [fee], "sell": [fee]})
        for multiple in (1, 2):
            view, _, _, period, model, capital, _ = inputs(data, multiple)
            terms = _benchmark_terms(model, capital)
            self.assertEqual(terms.report()["benchmark_gross_notional"], capital)
            self.assertGreater(terms.benchmark_return(view, period), model.benchmark_return(view, period))
            model.check(view, None, capital)

    def test_historical_comparison_keeps_ranks_and_forward_grades_separate(self):
        self.create()
        saved = {p: p.read_bytes() for p in self.book.iterdir()}
        standard = self.invoke("review-forecasts", *self.inputs, "--as-of", self.demo["as_of"])
        report = self.replay("--reservation-set-id", standard["reservation_set_id"])
        self.assertEqual(report["kind"], "historical_horizon_replay")
        self.assertFalse(report["verified_accuracy"] or report["verified_forward"] or report["automatic_promotion"])
        self.assertTrue(report["reservation_set_pinned"])
        compact = self.replay("--detail-limit", "0")
        self.assertEqual(report["evidence_id"], compact["evidence_id"])
        self.assertEqual(report["recorded_dates"], 6)
        for name in ("swing", "positional"):
            section = report[name]
            self.assertFalse(compact[name]["details"])
            self.assertEqual(compact[name]["latest"], section["latest"])
            original = standard["horizons"][name]
            self.assertIsNone(original["accuracy"])
            self.assertEqual(original["graded_sales"], 0)
            self.assertEqual(section["reservations"], original["reservations"])
            self.assertEqual(section["pending"], 0)
            self.assertEqual(section["mature"], original["reservations"])
            self.assertEqual(len(section["details"]), section["reservations"])
            for vintage in ("original", "latest"):
                summary = section[vintage]
                self.assertEqual(summary["complete_paths"], section["mature"])
                for multiple in ("normal", "doubled"):
                    metrics = summary[multiple]["all"]
                    self.assertEqual(sum(metrics["states"].values()), section["mature"])
                    self.assertGreater(metrics["completed"], 0)
                    self.assertEqual(metrics["completed"], metrics["profit_forecast"]["scored"])
                    self.assertIsNotNone(metrics["wilson_95_pct"])
                    self.assertIsNotNone(metrics["mean_net_return_pct"])
                    self.assertEqual(metrics["benchmark"]["matched"], metrics["completed"])
                    self.assertLessEqual(metrics["wins"], metrics["completed"])
                    self.assertNotIn("max_drawdown_pct", metrics)
                    if name == "positional":
                        self.assertIsNone(summary[multiple]["kept"]["net_win_rate_pct"])
            self.assertEqual(section["original"], section["latest"])
            for detail in section["details"]:
                self.assertIn(detail["rank"], (1, 2, 3))
                self.assertEqual(detail["original"], detail["latest"])
        self.assertEqual(saved, {p: p.read_bytes() for p in self.book.iterdir()})
        json.dumps(report, allow_nan=False)

    def test_no_partial_sale_and_independent_maturity_clocks(self):
        self.create()
        with patch("stock_pick_lab.horizon_replay.replay_sale", side_effect=AssertionError("premature exit")):
            pending = self.replay(day="2025-08-27")
        for name in ("swing", "positional"):
            section = pending[name]
            self.assertEqual(section["pending"], section["reservations"])
            self.assertEqual(section["mature"], 0)
            self.assertEqual(section["details"], [])
            self.assertIsNone(section["original"]["normal"]["all"]["net_win_rate_pct"])
        partial = self.replay(day="2025-10-01")
        self.assertEqual(partial["swing"]["pending"], 0)
        self.assertEqual(partial["positional"]["mature"], 0)

    def test_missed_date_and_edited_reservation_cannot_be_hidden(self):
        self.create()
        first, second, *_ = sorted(self.book.glob("*.reservation.json"))
        initial = self.replay()
        first.unlink()
        first.with_name(first.name.replace("reservation", "receipt")).unlink()
        with self.assertRaisesRegex(ValueError, "reservation"):
            self.replay("--reservation-set-id", initial["reservation_set_id"])
        later = self.replay("--detail-limit", "0")
        self.assertEqual(later["missed_dates"], [first.name.split(".")[0]])
        self.assertEqual(later["recorded_dates"], 5)
        self.assertEqual(later["swing"]["details"], [])
        self.assertLess(later["swing"]["reservations"], initial["swing"]["reservations"])
        record = json.loads(second.read_bytes())
        record["horizon_forecasts"][0]["rank"] = 4
        second.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            self.replay()

    def test_overlapping_windows_respect_each_terminal_decision_on_a_late_withdrawal(self):
        self.create()
        original = self.replay()
        section = original["positional"]
        row = next(row for row in section["details"]
                   if row["original"]["normal"]["status"] == "completed"
                   and row["original"]["normal"]["day"] < row["end_date"] < original["context"]["as_of"])
        data = json.loads(self.evidence.read_bytes())
        bar = next(b for b in data["bars"] if b["ticker"] == row["ticker"] and b["date"] == row["end_date"])
        data["bars"].append(dict(bar, revision=1, withdrawn=True, received_at=data["sessions"][-1]["open"]))
        self.evidence.write_text(json.dumps(data))
        revised = self.replay()["positional"]
        # The last window sees the withdrawal before its own terminal decision.
        # Earlier terminal views must remain exactly as they were.
        for before, after in zip(section["details"], revised["details"], strict=True):
            if before["end_date"] < original["context"]["as_of"]:
                self.assertEqual(before["original"], after["original"])
            else:
                self.assertEqual(after["original"], after["latest"])
        self.assertGreater(revised["original"]["excluded_paths"], 0)
        self.assertGreater(revised["coverage_lost"], 0)
        self.assertLess(revised["latest"]["complete_paths"], section["latest"]["complete_paths"])
        audit = next(v for v in revised["details"] if v["signal_date"] == row["signal_date"]
                     and v["ticker"] == row["ticker"])
        self.assertFalse(audit["latest"]["coverage"]["complete"])
        self.assertEqual(audit["latest"]["coverage"]["first_gap"], row["end_date"])
        self.assertEqual(audit["original"]["normal"], audit["latest"]["normal"])
        self.assertGreater(revised["latest"]["normal"]["excluded_completed"], 0)

    def test_book_without_horizon_forecasts_is_rejected(self):
        self.create("forecasts")
        with self.assertRaisesRegex(ValueError, "horizon"):
            self.replay()
