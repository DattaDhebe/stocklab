"""Fictional settled outcomes for two distinct, date-weighted priors."""

import hashlib
import json
import unittest
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Inexact, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.profit_reference import (
    check_profit_reference,
    load_profit_reference,
)


class ProfitReferenceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fictional.json"
        self.through = date(2025, 1, 10)
        self.first = {"date": "2025-01-01", "known_on": "2025-01-09",
                      "completed": 2, "wins": 1, "sale_rises": 0}
        self.second = {"date": "2025-01-02", "known_on": "2025-01-08",
                       "completed": 3, "wins": 1, "sale_rises": 3}
        self.data = {"format": 1, "model_id": "a1" * 32, "trained_through": "2025-01-10",
                     "dates": [self.first, self.second]}

    def load(self, **updates):
        self.path.write_text(json.dumps({**self.data, **updates}, indent=2), encoding="utf-8")
        return load_profit_reference(self.path, self.through)

    def test_equal_date_weights_single_rounding_and_canonical_input_digest(self):
        canonical = json.dumps(self.data, sort_keys=True, separators=(",", ":")).encode()
        expected = {"format": 1, "model_id": "a1" * 32, "trained_through": "2025-01-10",
                    "training_dates": 2, "completed": 5, "profit_prior": 5 / 12,
                    "sale_rise_prior": .5, "training_sha256": hashlib.sha256(canonical).hexdigest()}
        with localcontext(prec=6, rounding=ROUND_DOWN) as context:
            context.traps[Inexact] = True
            summary = self.load()
        self.assertEqual(summary, expected)
        self.assertNotEqual(summary["profit_prior"], 2 / 5)
        self.assertNotEqual(summary["sale_rise_prior"], 3 / 5)
        self.assertEqual(check_profit_reference(json.loads(json.dumps(expected)), self.through), expected)
        self.path.write_bytes(canonical)
        self.assertEqual(load_profit_reference(self.path, self.through), summary)
        self.first["known_on"] = "2025-01-10"
        self.assertNotEqual(self.load()["training_sha256"], summary["training_sha256"])

    def test_one_completed_sale_is_permitted_without_claiming_validation(self):
        sale = dict(self.first, completed=1, wins=1, sale_rises=0)
        summary = self.load(dates=[sale])
        self.assertEqual((summary["profit_prior"], summary["sale_rise_prior"]), (1., 0.))
        self.assertEqual(check_profit_reference(summary, self.through), summary)
        self.assertNotIn("dates", summary)

    def test_signal_dates_increase_and_all_outcomes_precede_the_cutoff(self):
        for rows in ([], {}, [None], [self.second, self.first], [self.first, self.first],
                     [dict(self.first, known_on="2024-12-31")], [dict(self.first, known_on=self.first["date"])],
                     [dict(self.first, known_on="2025-01-11")], [dict(self.first, date="20250101")],
                     [dict(self.first, date="2025-02-29")], [dict(self.first, known_on=None)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.load(dates=rows)
        with self.assertRaises(ValueError):
            self.load(trained_through="2025-01-08")
        with self.assertRaises(ValueError):
            self.load(trained_through="2025-01-11")

    def test_reject_missing_extra_and_unsupported_fields(self):
        for changes in ({"format": True}, {"format": 1.0}, {"format": 2}, {"model_id": "A1" * 32},
                        {"model_id": "0" * 63}, {"model_id": "g" * 64}, {"model_id": []},
                        {"extra": "unused"}, {"dates": [dict(self.first, future=0)]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.load(**changes)
        for fields in (self.first, self.data):
            for key in tuple(fields):
                value = fields.pop(key)
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    self.load()
                fields[key] = value

    def test_counts_are_bounded_json_integers(self):
        for key in ("completed", "wins", "sale_rises"):
            for value in (-1, None, "1", True, 1., float("nan"), float("inf"), 1_200_001):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.load(dates=[dict(self.first, **{key: value})])
        for invalid in ({"completed": 0, "wins": 0}, {"wins": 3}, {"sale_rises": 3}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.load(dates=[{**self.first, **invalid}])
        self.assertEqual(self.load(dates=[dict(self.first, completed=1_200_000)])["completed"], 1_200_000)

    def test_duplicate_fields_oversized_nested_and_noncanonical_numbers(self):
        original = json.dumps(self.data)
        for raw in (original.replace('"format": 1', '"format": 1, "format": 1'),
                    original.replace('"wins": 1', '"wins": 0, "wins": 1'),
                    original.replace('"sale_rises": 0', '"sale_rises": -0'),
                    original.replace('"sale_rises": 0', '"sale_rises": 1e9999'),
                    "[" * 1500 + "]" * 1500, "null", "[]"):
            self.path.write_text(raw, encoding="utf-8")
            with self.assertRaises(ValueError):
                load_profit_reference(self.path, self.through)
        with patch("stock_pick_lab.profit_reference._LIMIT", 50), self.assertRaises(ValueError):
            self.load()
        start = date(1990, 1, 1)
        rows = [dict(self.first, date=(start + timedelta(days=i)).isoformat()) for i in range(10_001)]
        with self.assertRaises(ValueError):
            self.load(dates=rows)

    def test_detached_summary_is_revalidated_before_reuse(self):
        summary = self.load()
        for updates in ({"format": False}, {"format": 2}, {"model_id": None}, {"training_sha256": "0" * 63},
                        {"training_dates": True}, {"training_dates": 0}, {"training_dates": 10_001},
                        {"completed": 1}, {"completed": 2_400_001}, {"completed": 5.0}, {"extra": 1},
                        {"trained_through": "2025-02-01"}, {"trained_through": "20250101"},
                        {"profit_prior": -1e-9}, {"profit_prior": True}, {"profit_prior": float("nan")},
                        {"sale_rise_prior": 1.01}, {"sale_rise_prior": float("inf")}, {"sale_rise_prior": "0"}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                check_profit_reference({**summary, **updates}, self.through)
        for invalid in (None, [], self.data, {k: v for k, v in summary.items() if k != "completed"}):
            with self.assertRaises(ValueError):
                check_profit_reference(invalid, self.through)
        for cutoff in ("2025-01-10", datetime(2025, 1, 10), date(2025, 1, 9)):
            with self.assertRaises(ValueError):
                check_profit_reference(summary, cutoff)
            with self.assertRaises(ValueError):
                load_profit_reference(self.path, cutoff)
