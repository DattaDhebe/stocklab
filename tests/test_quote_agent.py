"""Read-only local diagnostics for the stock-picking agent."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.quotes import attach_quotes


class AgentQuoteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.cli = parser()
        self.evidence = self.folder / "demo.evidence.json"
        self.quotes = self.folder / "demo.quotes.json"
        self.invoke("demo", "--format", "evidence", "--market", "us", "--output", str(self.evidence))
        self.invoke("demo", "--format", "quotes", "--market", "us", "--output", str(self.quotes))
        self.inputs = ["--evidence", str(self.evidence), "--as-of", "2025-12-31", "--selector", "full"]
        self.options = ["--quotes", str(self.quotes)]

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def test_health_and_price_comparison_cannot_change_stock_research(self):
        review = self.invoke("review-quotes", *self.inputs, *self.options)
        self.assertEqual(review["counts"]["discrepancy"], 1)
        health = self.invoke("data-health", *self.inputs, *self.options)["quote_check"]
        self.assertEqual(health["counts"], review["counts"])
        self.assertNotIn("rows", health)
        self.assertFalse(health["verified_price_age"])
        for command in ("pick-stocks", "analyze"):
            args = [command, *self.inputs, "--ticker", "XNAS:SPL_WAVE"]
            baseline = self.invoke(*args)
            actual = self.invoke(*args, *self.options)
            self.assertEqual(actual.pop("quote_check"), health)
            row = actual["matches"][0] if "matches" in actual else actual
            quote = row.pop("quote_observation")
            self.assertEqual(quote["status"], "discrepancy")
            self.assertIsNone(quote["secondary"]["event_at"])
            self.assertEqual(actual, baseline)
        with self.assertRaises(ValueError):
            self.invoke("data-health", *self.inputs, "--max-gap-pct", "3")

    def test_python_callers_cannot_reuse_quotes_on_another_decision_or_snapshot(self):
        review = self.invoke("review-quotes", *self.inputs, *self.options)
        result = self.invoke("pick-stocks", *self.inputs, "--ticker", "XNAS:ALPHA")
        for change in ({"session": "2026-01-02"}, {"compared_at": "2025-12-31T21:05:00.000001Z"},
                       {"currency": "EUR"}, {"exchange": "XLON"}, {"unit_scale": .01}, {"input_id": "other"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                attach_quotes(result, {**review, **change})
        earlier = self.invoke("pick-stocks", "--evidence", str(self.evidence), "--as-of", "2025-12-30",
                              "--selector", "full", "--ticker", "XNAS:ALPHA")
        with self.assertRaises(ValueError):
            attach_quotes(earlier, review)
        self.assertNotIn("quote_check", earlier)

    def test_quote_filter_requires_the_same_issuer_and_exact_comparison_values(self):
        data = json.loads(self.quotes.read_bytes())
        for row in (data["listings"][0], data["primary"]["quotes"][0], data["secondary"]["quotes"][0]):
            row["issuer"] = "past-owner"
        self.quotes.write_text(json.dumps(data))
        result = self.invoke("analyze", *self.inputs, *self.options, "--ticker", "XNAS:ALPHA")
        self.assertIsNone(result["quote_observation"])
        self.assertEqual(result["quote_check"]["counts"]["withheld"], 1)
        gap = "2.39999999999999999999"
        result = self.invoke("review-quotes", *self.inputs, *self.options, "--max-gap-pct", gap)
        self.assertEqual(result["max_gap_pct_exact"], gap)
        self.assertEqual(result["counts"]["discrepancy"], 1)
