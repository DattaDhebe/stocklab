"""Freeze a fictional cross section, then extend its history."""

import hashlib
import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab.archive import review_archive
from stock_pick_lab.data import Bar
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.research import LOOKBACK, Market
from stock_pick_lab.snapshot import _record, capture, evaluate
from tests.test_evidence import fixture


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "private.snapshot.json"
        self.days = [date(2024, 1, 1) + timedelta(days=i) for i in range(LOOKBACK + 3)]
        self.bars = []
        for i, day in enumerate(self.days):
            for symbol in ("A", "B", "C"):
                price = 100 + 0.2 * i + (i % 2) * 0.1
                if symbol == "C":
                    price = 240 - price
                self.bars.append(Bar(day, "NSE", symbol, price, price + 1, price - 1, price, 100))
        self.base = Market(self.bars, self.days[-4])
        self.later = Market(self.bars, self.days[-1])

    def test_exclusive_record_includes_nonselected_and_rejected_rows(self):
        receipt = capture(self.base, self.path, limit=1)
        self.assertEqual(receipt["selected"], ["NSE:A"])
        self.assertEqual(receipt["watch_count"], 2)
        self.assertEqual(receipt["excluded_count"], 1)
        rows = json.loads(self.path.read_text())["candidates"]
        self.assertEqual([r["status"] for r in rows], ["WATCH", "WATCH", "NO_TRADE"])
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            capture(self.base, self.path)

    def test_pending_then_exact_horizon_reordered_input(self):
        capture(self.base, self.path, limit=1, horizon=2, cost_bps=0)
        pending = evaluate(Market(self.bars, self.days[-3]), self.path)
        self.assertEqual(pending["sessions_needed"], 1)
        self.assertNotIn("picks", pending)
        report = evaluate(Market(self.bars[::-1], self.days[-1]), self.path)
        self.assertEqual(report["last_session"], self.days[-2].isoformat())
        self.assertEqual(report["picks"]["resolved_trades"], 1)
        self.assertEqual(report["watch_pool"]["resolved_trades"], 2)
        self.assertEqual(report["vs_watch_pool"]["mean_excess_pp"], 0)
        self.assertEqual(report["selected_outcomes"][0]["entry"], 140)

    def test_future_valuation_rejected_before_snapshot_or_archive_grading(self):
        data = fixture()
        day = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), day, None).market()
        signal = market.at(199)
        with patch("stock_pick_lab.snapshot.datetime") as clock:
            clock.now.return_value = signal.cutoff
            capture(signal.market(), self.path, economic=True)
            before = self.path.read_bytes()
            clock.now.return_value = market.evidence.cutoff - timedelta(microseconds=1)
            with (patch("stock_pick_lab.snapshot.evaluate_choices") as grade,
                  self.assertRaisesRegex(ValueError, "valuation")):
                evaluate(market, self.path)
            grade.assert_not_called()
            for scheduled in (False, True):
                with (patch("stock_pick_lab.archive.evaluate_choices") as grade,
                      self.assertRaisesRegex(ValueError, "valuation")):
                    review_archive(market, [self.path], scheduled=scheduled)
                grade.assert_not_called()
            clock.now.return_value = market.evidence.cutoff
            self.assertEqual(evaluate(market, self.path)["status"], "evaluated")
            self.assertEqual(review_archive(market, [self.path], scheduled=True)["mature_dates"], 1)
            self.assertEqual(before, self.path.read_bytes())

    def test_csv_dates_must_be_reached_before_capture_and_evaluation(self):
        start = datetime.combine(self.base.as_of, time(), UTC)
        end = datetime.combine(self.later.as_of, time(), UTC)
        with patch("stock_pick_lab.snapshot.datetime") as clock:
            clock.now.return_value = start - timedelta(microseconds=1)
            for economic in (False, True):
                with self.assertRaisesRegex(ValueError, "session"):
                    capture(self.base, self.path, economic=economic)
                self.assertFalse(self.path.exists())
            clock.now.return_value = start
            capture(self.base, self.path, horizon=3)
            clock.now.return_value = end - timedelta(microseconds=1)
            with self.assertRaisesRegex(ValueError, "valuation"):
                evaluate(self.later, self.path)
            clock.now.return_value = end
            self.assertEqual(evaluate(self.later, self.path)["status"], "evaluated")

    def test_recomputed_csv_snapshot_with_premature_capture_is_invalid(self):
        early = datetime.combine(self.base.as_of, time(), UTC) - timedelta(microseconds=1)
        saved = _record(self.base, self.base.as_of, early.isoformat(), 1, 3, 0)
        self.path.write_text(json.dumps(saved), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "session"):
            evaluate(self.later, self.path)

    def test_unavailable_decision_cannot_be_replaced_by_custom_same_day_cutoff(self):
        data = fixture()
        session = data["sessions"][-1]
        day = date.fromisoformat(session["date"])
        early = datetime.fromisoformat(session["close"]).astimezone(UTC)
        market = Evidence(_Manifest(data), day, early).market()
        saved = _record(market, day, early.isoformat(), 3, 5, None, economic=True)
        self.path.write_text(json.dumps(saved), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "decision"):
            evaluate(market, self.path)

    def test_small_positive_survives_snapshot_while_a_fractional_fee_tie_stays_flat(self):
        capture(self.base, self.path, limit=1, horizon=1, cost_bps=.3)
        before = self.path.read_bytes()
        for close, sign in ((140.00420000001, 1), (140.0042, 0), (140.00419999999, -1)):
            later = [replace(b, close=close) if b.date == self.days[-3] else b for b in self.bars]
            result = evaluate(Market(later, self.days[-1]), self.path)
            with self.subTest(close=close):
                self.assertEqual(result["picks"]["wins"], int(sign > 0))
                self.assertEqual(result["watch_pool"]["wins"], 2 * (sign > 0))
                self.assertEqual(result["picks"]["profit_factor"], 0 if sign < 0 else None)
                self.assertEqual(result["selected_outcomes"][0]["net_return"], sign / 14_000_000_000_000)
        self.assertEqual(self.path.read_bytes(), before)

    def test_lossy_rewrite_of_recorded_cost_is_rejected(self):
        capture(self.base, self.path, cost_bps=.3)
        raw = self.path.read_text(encoding="utf-8")
        rewritten = raw.replace('"cost_bps": 0.3', '"cost_bps": 0.300000000000000001')
        self.assertNotEqual(raw, rewritten)
        self.path.write_text(rewritten, encoding="utf-8")
        with self.assertRaises(ValueError):
            evaluate(self.later, self.path)

    def test_original_prefix_and_settings_required(self):
        capture(self.base, self.path)
        self.bars[0] = replace(self.bars[0], volume=99)
        for edited in (Market(self.bars, self.days[-1]),
                       Market(self.bars[3:], self.days[-1]),
                       Market([replace(self.bars[0], volume=100)] + self.bars[1:],
                              self.days[-1], min_turnover=1)):
            with self.assertRaisesRegex(ValueError, "changed"):
                evaluate(edited, self.path)

    def test_recompute_ranking_even_if_checksum_is_replaced(self):
        capture(self.base, self.path)
        saved = json.loads(self.path.read_text())
        saved["candidates"][0]["score"] = 99.5
        del saved["record_sha256"]
        encoded = json.dumps(saved, sort_keys=True, separators=(",", ":")).encode()
        saved["record_sha256"] = hashlib.sha256(encoded).hexdigest()
        self.path.write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError, "changed"):
            evaluate(self.later, self.path)

    def test_missing_and_skipped_outcomes_stay_in_counts(self):
        capture(self.base, self.path, limit=2, horizon=2)
        later = [b for b in self.bars if not (b.symbol == "A" and b.date == self.days[-3])]
        later = [replace(b, open=50, low=50) if b.symbol == "B" and b.date == self.days[-3]
                 else b for b in later]
        picks = evaluate(Market(later, self.days[-1]), self.path)["picks"]
        self.assertEqual(picks["unresolved"], 1)
        self.assertEqual(picks["skips"], 1)
        self.assertIsNone(picks["total_return_pct"])

    def test_invalid_inputs_never_capture(self):
        for kwargs in ({"horizon": 0}, {"limit": True}, {"cost_bps": float("nan")}):
            with self.assertRaises(ValueError):
                capture(self.base, self.path, **kwargs)
        with self.assertRaises(ValueError):
            capture(Market(self.bars, self.days[-1] + timedelta(days=1)), self.path)
        self.assertFalse(self.path.exists())
        self.path.write_text('{"settings": {}, "settings": {}}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            evaluate(self.later, self.path)
