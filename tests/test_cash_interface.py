"""The historical participation comparison is opt-in and fixed at server startup."""

import asyncio
import json
import sys
import unittest
from datetime import date, datetime
from importlib.util import find_spec
from unittest.mock import patch

from stock_pick_lab.demo import participation_panel
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_replay import replay_horizons
from stock_pick_lab.validation import _digest
from tests import test_horizon_replay


class ParticipationCashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = c = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(c.doCleanups)
        c.setUp()
        c.create("slot-replay")
        cls.day = date.fromisoformat(c.demo["as_of"])
        cls.market = load_evidence(c.evidence, cls.day).market(selector="full")
        cls.history = load_forecast_history(cls.market, c.book, c.demo["study_id"])
        cls.start = date.fromisoformat(c.demo["first_signal"])
        cls.stop = date(2025, 12, 25)
        cls.path = c.root / "venue panel.json"
        indices = cls.history.planned_indexes
        data = participation_panel(cls.market, include=set(cls.market.sessions[indices[0] - 25:indices[-1]]))
        cls.path.write_text(json.dumps(data), encoding="utf8")
        cls.panel = load_evidence(cls.path, cls.day).market()
        cls.options = ("--participation-panel", str(cls.path), "--cash-from", str(cls.start),
                       "--release-before", str(cls.stop))

    def test_frequency_comparison_preserves_participation_receipts_and_labels_short_history(self):
        original = self.case.replay(*self.options)
        full = self.case.replay(*self.options, "--qualification-history")
        row = full["qualification_history"]
        self.assertEqual(full["participation_cash"], original["participation_cash"])
        self.assertNotEqual(full["evidence_id"], original["evidence_id"])
        self.assertTrue(row["synthetic"])
        self.assertEqual(row["cash_review_id"], original["participation_cash"]["review_id"])
        self.assertEqual(row["challenger"], "participation")
        self.assertFalse(row["verified_accuracy"])
        self.assertEqual(sum(v["scheduled_dates"] for v in row["periods"].values()), 6)
        self.assertTrue(all(not p["comparison_dates"] for p in row["periods"].values()))
        self.assertEqual(row, self.case.replay(*self.options, "--qualification-history", "--qualification-summary"))
        for args, reason in ((("--qualification-history",), "two-stage-cash"),
                             (("--qualification-summary",), "qualification-history"),
                             ((*self.options, "--qualification-history", "--qualification-summary", "--cash-summary"),
                              "one summary")):
            with self.assertRaisesRegex(ValueError, reason):
                self.case.replay(*args)

    def test_qualification_chart_uses_the_same_review_as_the_replay(self):
        from stock_pick_lab.order_dashboard import write_order_dashboard

        c = self.case
        path = c.root / "qualification.html"
        full = c.replay(*self.options, "--qualification-history", "--funded-horizons",
                        "--order-dashboard", str(path))
        page = path.read_text(encoding="utf8")
        self.assertIn("Does issuer history change the pick?", page)
        self.assertNotIn(full["qualification_history"]["review_id"], page)
        full["participation_cash"]["review_id"] = "0" * 64
        target = c.root / "mismatched.html"
        with self.assertRaises(ValueError):
            write_order_dashboard(full, target)
        self.assertFalse(target.exists())

    def test_reservations_bind_the_participation_report_without_changing_its_original_ledger(self):
        original = self.case.replay(*self.options)
        augmented = self.case.replay(*self.options, "--cash-reservations")
        self.assertEqual(original["participation_cash"], augmented["participation_cash"])
        self.assertNotEqual(original["evidence_id"], augmented["evidence_id"])
        row = augmented["cash_reservations"]
        self.assertEqual(row["challenger"], "participation")
        self.assertTrue(row["synthetic"])
        self.assertEqual(row["cash_review_id"], original["participation_cash"]["review_id"])

    def test_required_options_precede_loading_evidence_and_serve_requires_replay(self):
        c = self.case
        panel = ("--participation-panel", str(c.root / "absent.json"))
        start, stop = self.options[2:4], self.options[4:]
        for args, reason in (
            (panel, "cash-from"),
            ((*panel, *start), "release-before"),
            ((*panel, *stop), "cash-from"),
            (start, "participation-panel"),
            (("--participation-pin", "0" * 64), "participation-panel"),
            ((*panel, "--cash-from", str(self.stop), *stop), "cash-from"),
            ((*panel, "--cash-from", str(self.day), *stop), "cash-from"),
            ((*panel, *start, *stop, "--participation-pin", "abcd"), "digest"),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, reason), \
                    patch("stock_pick_lab.__main__.load_evidence", side_effect=AssertionError("unexpected evidence")):
                c.replay(*args)
        for args in (panel, start, ("--participation-pin", "0" * 64)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "horizon-replay"):
                c.invoke("serve", *c.inputs, "--as-of", str(self.day), *args)

    def test_python_accepts_only_dated_evidence_and_explicit_exchange_dates(self):
        options = {"participation_panel": self.panel, "cash_from": self.start, "release_before": self.stop}
        for changes in ({"participation_panel": None}, {"participation_panel": self.path},
                        {"cash_from": datetime(2025, 8, 20)}, {"cash_from": self.stop},
                        {"release_before": str(self.stop)}, {"participation_pin": True}):
            with self.subTest(options=changes), self.assertRaises(ValueError):
                replay_horizons(self.market, self.history, **(options | changes))

    def test_cash_review_binds_panel_and_preserves_existing_results(self):
        with patch("stock_pick_lab.cash_replay.compare_cash", side_effect=AssertionError("unexpected comparison")):
            ordinary = self.case.replay(*self.options[4:])
        self.assertNotIn("participation_cash", ordinary)
        result = self.case.replay(*self.options)
        review = result["participation_cash"]
        self.assertEqual(review["cash_from"], str(self.start))
        self.assertEqual(review["release_before"], str(self.stop))
        self.assertEqual(review["method"], "participation-cash-v1")
        self.assertEqual(result["evidence_id"], _digest([ordinary["evidence_id"], review["method"], review["review_id"]]))
        for fields in ("swing", "positional", "release_review", "reservation_set_id"):
            self.assertEqual(ordinary[fields], result[fields])
        for field in ("verified_accuracy", "verified_forward", "automatic_promotion", "trading_authority",
                      "shared_capital"):
            self.assertIs(review[field], False)
        pinned = replay_horizons(self.market, self.history, participation_panel=self.panel, cash_from=self.start,
                                 release_before=self.stop, participation_pin=review["participation"]["digest"])
        self.assertEqual(pinned, result)
        with self.assertRaises(ValueError):
            self.case.replay(*self.options, "--participation-pin", "0" * 64)
        json.dumps(result, allow_nan=False)

    def test_summary_is_a_bounded_view_of_the_same_historical_comparison(self):
        from stock_pick_lab.cash_replay import cash_summary
        full = self.case.replay(*self.options)
        summary = self.case.replay(*self.options, "--cash-summary", "--detail-limit", "0")
        self.assertEqual(summary, cash_summary(full))
        self.assertEqual(summary["evidence_id"], full["evidence_id"])
        self.assertEqual(summary["costs"], full["costs"])
        self.assertEqual(summary["capital_per_listing"], full["capital_per_listing"])
        self.assertEqual(summary["reservation_set_id"], full["reservation_set_id"])
        self.assertEqual(summary["context"], full["context"])
        self.assertTrue(summary["synthetic"])
        self.assertEqual(summary["panel_digest"], full["participation_cash"]["participation"]["digest"])
        self.assertFalse(summary["automatic_promotion"] or summary["verified_accuracy"] or summary["shared_capital"])
        self.assertEqual(len(summary["cases"]), 8)
        self.assertEqual(summary["swing"]["status"], "insufficient_evidence")
        self.assertEqual(summary["positional"]["withheld_dates"], 5)
        self.assertEqual(summary["swing"]["ordering"]["released"],
                         full["participation_cash"]["swing"]["released"]["ordering"])
        self.assertEqual(summary["positional"]["ordering"]["released"]["mature_dates"], 1)
        self.assertEqual(summary["cases"][0]["missing_forecast"],
                         full["participation_cash"]["swing"]["released"]["normal"]["top_3"]["missing_forecast"])
        self.assertIn("missing_forecast", summary["cases"][0]["checks"]["missing"])
        self.assertNotIn("observations_digest", json.dumps(summary))
        self.assertNotIn("orders", summary["cases"][0])
        self.assertLess(len(json.dumps(summary)), len(json.dumps(full)) // 3)
        detached = cash_summary(full)
        detached["cases"][0]["checks"]["missing"].clear()
        self.assertEqual(summary, cash_summary(full))
        with self.assertRaisesRegex(ValueError, "participation-panel"):
            self.case.replay("--cash-summary")
        with self.assertRaisesRegex(ValueError, "participation"):
            cash_summary(self.case.replay())

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to test the agent connection")
    def test_mcp_uses_only_the_startup_panel_and_exposes_typed_cash_results(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        args = [*self.options, "--detail-limit", "0", "--retry-after-receipt"]
        expected = self.case.replay(*args)
        review = expected["participation_cash"]
        self.assertTrue(expected["retry_after_receipt"])
        self.assertEqual(review["swing"]["details"], [])
        params = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "stock_pick_lab", "serve", "--horizon-replay", *self.case.inputs, "--as-of", str(self.day),
            *args, "--participation-pin", review["participation"]["digest"],
        ])

        async def check():
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool = next(t for t in (await client.list_tools()).tools if t.name == "replay_horizons")
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertFalse(tool.annotations.openWorldHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                self.assertIn("participation_cash", tool.description)
                self.assertIn("participation_cash", tool.outputSchema["required"])
                for field in ("cash_from", "shared_capital", "training_dates", "details_omitted"):
                    self.assertIn(field, json.dumps(tool.outputSchema))
                before = self.path.read_bytes()
                try:
                    self.path.write_bytes(b"{}")
                    from stock_pick_lab.cash_replay import cash_summary
                    brief = next(t for t in (await client.list_tools()).tools if t.name == "review_cash_forecasts")
                    self.assertEqual(brief.inputSchema["properties"], {})
                    self.assertTrue(brief.annotations.readOnlyHint)
                    self.assertFalse(brief.annotations.openWorldHint)
                    self.assertIn("observed_sales", json.dumps(brief.outputSchema))
                    for field in ("first_choices", "outside_top_three", "extra_bias", "shared_unresolved"):
                        self.assertIn(field, json.dumps(brief.outputSchema))
                    selected = await client.call_tool(brief.name, {})
                    self.assertFalse(selected.isError)
                    self.assertEqual(selected.structuredContent, cash_summary(expected))
                    response = await client.call_tool(tool.name, {})
                    self.assertFalse(response.isError)
                    self.assertEqual(response.structuredContent, expected)
                finally:
                    self.path.write_bytes(before)

        asyncio.run(check())
