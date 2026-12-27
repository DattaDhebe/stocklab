"""A distribution cannot be credited before the last required review."""

import json
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.economics import evaluate_choices
from stock_pick_lab.evidence import _Manifest
from tests.test_action_times import capture, market
from tests.test_evidence import fixture


class ReviewReceiptTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=206)
        days = self.data["sessions"]
        self.row = days[201]
        self.action = {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend",
                       "amount": .1, "ex_date": self.row["date"], "known_at": days[200]["decision"],
                       "pay_date": days[203]["date"], "settled_at": days[203]["decision"]}
        self.data["actions"] = [self.action]
        self.late = days[205]["decision"]

    def test_distinct_payment_review_delays_accounting_and_label_in_the_original_window(self):
        original = market(self.data)
        signal = capture(original.at(199).market())
        self.action["settlement_reviewed_at"] = self.late
        final = market(self.data)
        self.assertEqual(signal, capture(final.at(199).market()))
        early = final.at(204)
        self.assertNotEqual(early.input_id, original.at(204).input_id)
        pending, = early.actions["XNAS:007.A"]
        self.assertFalse(pending["settled"])
        self.assertIsNone(pending["pay_date"])
        self.assertNotIn("settlement_reviewed_at", pending)
        outcome, = evaluate_choices(early.market(), signal["choices"])["outcomes"]
        self.assertEqual(outcome["reason"], "dividend_unresolved")
        complete, = evaluate_choices(final, signal["choices"])["outcomes"]
        self.assertEqual(complete["reason"], "time")
        expected = datetime.fromisoformat(self.late).astimezone(UTC).isoformat()
        self.assertEqual(complete["label_available_at"], expected)

    def test_inventory_receipt_binds_input_only_when_its_review_is_known(self):
        first = market(self.data)
        self.row["actions_received_at"] = self.row["close"]
        second = market(self.data)
        self.assertNotEqual(first.evidence.input_id, second.evidence.input_id)
        self.assertEqual(first.at(200).input_id, second.at(200).input_id)
        self.assertEqual(first.candidates(205), second.candidates(205))
        self.row["actions_received_at"] = self.row["actions_reviewed_at"]
        _Manifest(self.data)
        self.row["actions_received_at"] = self.row["decision"]
        with self.assertRaises(ValueError):
            _Manifest(self.data)

    def test_clock_pairs_must_be_ordered_and_exact(self):
        for row, field in ((self.row, "actions_received_at"), (self.action, "settlement_reviewed_at")):
            for invalid in ("2025-10-10T00:00:00.000000001Z", "2025-10-10T00:00:00+00:60"):
                row[field] = invalid
                with self.assertRaisesRegex(ValueError, "timestamp"):
                    _Manifest(self.data)
            del row[field]
        self.action["settlement_reviewed_at"] = self.row["close"]
        with self.assertRaises(ValueError):
            _Manifest(self.data)
        del self.action["settled_at"]
        self.action["settlement_reviewed_at"] = self.late
        with self.assertRaises(ValueError):
            _Manifest(self.data)

    def test_partial_batch_cannot_revise_an_earlier_settlement(self):
        with TemporaryDirectory() as folder:
            base, batch, output = [Path(folder) / p for p in ("base", "batch", "output")]
            base.write_text(json.dumps(self.data))
            self.action["settlement_reviewed_at"] = self.late
            batch.write_text(json.dumps(self.data))
            with self.assertRaisesRegex(ValueError, "Conflicting actions"):
                extend_evidence(base, batch, output)
            self.assertFalse(output.exists())
            del self.action["settlement_reviewed_at"]
            del self.action["pay_date"], self.action["settled_at"]
            self.data["sessions"].pop()
            self.data["bars"] = self.data["bars"][:-2]
            base.write_text(json.dumps(self.data))
            result = extend_evidence(base, batch, output)
            self.assertEqual(result["groups"]["actions"]["supplemented"], 1)
            self.assertEqual(extend_evidence(output, batch, output)["updated"], 0)
