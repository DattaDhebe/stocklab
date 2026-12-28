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
                    response = await client.call_tool(tool.name, {})
                    self.assertFalse(response.isError)
                    self.assertEqual(response.structuredContent, expected)
                finally:
                    self.path.write_bytes(before)

        asyncio.run(check())
