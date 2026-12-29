"""Exercise the local risk book through the CLI and the optional read-only agent."""

import asyncio
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from decimal import Decimal
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.portfolio_risk import write_risk_demo

HAS_MCP = find_spec("mcp") is not None
if HAS_MCP:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

CLI = [sys.executable, "-B", "-m", "stock_pick_lab"]


def _demo(cli, root, venue):
    evidence = root / f"{venue} evidence.json"
    book = root / f"{venue} risk.json"
    for kind, path in (("evidence", evidence), ("risk", book)):
        run(cli.parse_args(["demo", "--format", kind, "--market", venue, "--output", str(path)]))
    return evidence, book


def _inputs(evidence, book):
    return ["--evidence", str(evidence), "--as-of", "2025-12-31", "--risk-book", str(book)]


class RiskInterfaceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cli = parser()

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def test_correlation_demo_uses_twenty_returns_through_the_previous_session(self):
        expected = {"india": .55893447, "uk": .33503460, "japan": .09846397, "us": .09396547}
        for venue, coefficient in expected.items():
            with self.subTest(venue=venue):
                evidence = self.root / f"{venue} evidence.json"
                sizing = self.root / f"{venue} sizing.json"
                book = self.root / f"{venue} correlation.json"
                for kind, path in (("risk-correlation", book), ("risk-sizing", sizing), ("evidence", evidence)):
                    demo = self.invoke("demo", "--market", venue, "--format", kind, "--output", str(path))
                    self.assertEqual(demo["format"], kind)
                original = {p: p.read_bytes() for p in (evidence, sizing, book)}
                data = json.loads(original[book])
                self.assertEqual(data["format"], 2)
                self.assertEqual(data["proposal"]["max_abs_correlation_bps"], 8000)
                held, = data["positions"]
                control = self.invoke("review-risk", *_inputs(evidence, sizing))
                report = self.invoke("review-risk", *_inputs(evidence, book))
                self.assertIs(report["synthetic"], True)
                self.assertIs(report["trading_authority"], False)
                self.assertNotEqual(report["risk_id"], control["risk_id"])
                self.assertEqual(len(report["reviews"]), 3)
                for row, baseline in zip(report["reviews"], control["reviews"], strict=True):
                    self.assertNotIn("correlation", baseline)
                    self.assertEqual(row["joint_quantity"], baseline["joint_quantity"])
                    self.assertFalse(row["proposal_reasons"])
                    check = row["correlation"]
                    self.assertEqual(check["policy"], "paper-absolute-correlation-v1")
                    self.assertEqual((check["status"], check["max_abs_correlation_bps"]), ("clear", 8000))
                    self.assertEqual((check["first_session"], check["last_session"]), ("2025-12-02", "2025-12-30"))
                    self.assertRegex(check["reference_id"], r"^[a-f0-9]{64}$")
                    pair, = check["pairs"]
                    self.assertEqual((pair["ticker"], pair["issuer"]), (held["ticker"], held["issuer"]))
                    self.assertEqual((pair["observations"], pair["status"], pair["reason"]), (20, "clear", None))
                    self.assertAlmostEqual(pair["coefficient"], coefficient, places=6)
                self.assertEqual(original, {p: p.read_bytes() for p in original})

    def test_volume_demo_only_sizes_after_both_feeds_reach_the_approval_floor(self):
        for venue in ("india", "uk", "japan", "us"):
            with self.subTest(venue=venue):
                volume = self.root / f"{venue} volume.json"
                sizing = self.root / f"{venue} sizing.json"
                evidence = self.root / f"{venue} evidence.json"
                for kind, path in (("risk-volume", volume), ("risk-sizing", sizing), ("evidence", evidence)):
                    demo = self.invoke("demo", "--market", venue, "--format", kind, "--output", str(path))
                    self.assertEqual(demo["format"], kind)
                direct = self.root / f"{venue} direct.json"
                self.assertEqual(write_risk_demo(direct, venue, volume=True)["format"], "risk-volume")
                book = json.loads(volume.read_bytes())
                self.assertEqual(json.loads(direct.read_bytes()), book)
                history = book["proposal"]["entry_history"]
                for key in ("steps", "decisions"):
                    self.assertEqual([r["approval_quote"]["session_volume"] for r in history[key]], [1000, 900])
                original = {path: path.read_bytes() for path in (volume, sizing, evidence)}
                control = self.invoke("review-risk", *_inputs(evidence, sizing))["reviews"]
                report = self.invoke("review-risk", *_inputs(evidence, volume))
                self.assertEqual(report["format"], 2)
                self.assertIs(report["synthetic"], True)
                self.assertIs(report["trading_authority"], False)
                self.assertFalse(report["first_breaches"])
                readings = [(None, 1000, "primary_volume_missing"),
                            (1000, 999, "secondary_volume_regressed"), (1000, 1100, None)]
                for row, baseline, (a, b, issue) in zip(report["reviews"], control, readings, strict=True):
                    self.assertNotIn("proposal_volume", baseline)
                    self.assertEqual(row["proposal_volume"], {"floor": 1000, "approvals": 2,
                                                               "primary": a, "secondary": b})
                    self.assertEqual(row["status"], "clear")
                    self.assertIsNone(row["first_incomplete_at"])
                    self.assertEqual(row["joint_quantity"], None if issue else baseline["joint_quantity"])
                    for side in ("primary", "secondary"):
                        self.assertEqual(row[side]["equity"], baseline[side]["equity"])
                        if issue:
                            self.assertNotIn("proposal", row[side])
                        else:
                            self.assertEqual(row[side]["proposal"], baseline[side]["proposal"])
                    if issue:
                        self.assertEqual(row["entry_check"], "proposal_unavailable")
                        self.assertTrue(any(r.endswith("/" + issue) for r in row["proposal_reasons"]))
                    else:
                        self.assertFalse(row["proposal_reasons"])
                        self.assertEqual(row["entry_check"], baseline["entry_check"])
                self.assertEqual(original, {path: path.read_bytes() for path in original})

    def test_trade_demo_withholds_sizes_only_after_the_completed_bar_disputes_a_print(self):
        for venue in ("india", "uk", "japan", "us"):
            with self.subTest(venue=venue):
                evidence = self.root / f"{venue} evidence.json"
                sizing = self.root / f"{venue} sizing.json"
                trades = self.root / f"{venue} trades.json"
                for kind, path in (("risk-trades", trades), ("evidence", evidence), ("risk-sizing", sizing)):
                    demo = self.invoke("demo", "--market", venue, "--format", kind, "--output", str(path))
                    if kind == "risk-trades":
                        self.assertEqual(demo["format"], kind)
                        self.assertIs(demo["synthetic"], True)
                original = {path: path.read_bytes() for path in (evidence, sizing, trades)}
                ordinary = self.invoke("review-risk", *_inputs(evidence, sizing))["reviews"]
                self.assertTrue(all("trade_audit" not in row for row in ordinary))
                report = self.invoke("review-risk", *_inputs(evidence, trades))
                self.assertEqual(report["format"], 2)
                self.assertIs(report["synthetic"], True)
                self.assertIs(report["trading_authority"], False)
                self.assertEqual(report["first_breaches"], {})
                self.assertEqual(report["status"], "withheld")
                first, forming, closed = report["reviews"]
                audit = {"retained": 2, "checked": 1, "pending": 1, "forming": 0, "conflicts": 0}
                self.assertEqual(first["trade_audit"], audit)
                self.assertEqual(forming["trade_audit"], {**audit, "forming": 1})
                for row, control in zip((first, forming), ordinary[:2], strict=True):
                    self.assertEqual(row["status"], "clear")
                    self.assertGreater(row["joint_quantity"], 0)
                    self.assertEqual(row["joint_quantity"], control["joint_quantity"])
                for field, count in (("retained", 2), ("checked", 2), ("pending", 0), ("conflicts", 1)):
                    self.assertEqual(closed["trade_audit"][field], count)
                self.assertTrue(any(r.endswith("/primary_size_above_volume") for r in closed["reasons"]))
                self.assertEqual(closed["status"], "withheld")
                self.assertIsNone(closed["joint_quantity"])
                for side in ("primary", "secondary"):
                    self.assertEqual(closed[side]["equity"], ordinary[-1][side]["equity"])
                self.assertEqual(original, {path: path.read_bytes() for path in original})

    def test_sizing_demo_uses_each_venues_lots_and_both_quote_reports(self):
        expected = {"india": [103, 101, 37], "uk": [101, 99, 36],
                    "japan": [100, 100, 0], "us": [105, 103, 38]}
        for venue, caps in expected.items():
            with self.subTest(venue=venue):
                evidence, _ = _demo(self.cli, self.root, venue)
                book = self.root / f"{venue} sizing.json"
                demo = self.invoke("demo", "--market", venue, "--format", "risk-sizing", "--output", str(book))
                self.assertEqual(demo["format"], "risk-sizing")
                report = self.invoke("review-risk", *_inputs(evidence, book))
                self.assertEqual(report["format"], 2)
                self.assertEqual([r["joint_quantity"] for r in report["reviews"]], caps)
                for r in report["reviews"]:
                    proposals = [r[side]["proposal"] for side in ("primary", "secondary")]
                    self.assertEqual(min(p["capacity"] for p in proposals), r["joint_quantity"])
                    self.assertTrue(all(p["next_lot_limits"] for p in proposals))
                    self.assertTrue(all(p["lot"] == (100 if venue == "japan" else 1) for p in proposals))

    def test_four_venues_keep_the_original_suspension_after_recovery(self):
        identifiers = set()
        for venue in ("india", "japan", "uk", "us"):
            with self.subTest(venue=venue):
                paths = _demo(self.cli, self.root, venue)
                original = {p: p.read_bytes() for p in paths}
                report = self.invoke("review-risk", *_inputs(*paths))
                self.assertEqual(report["kind"], "portfolio_risk")
                self.assertIs(report["synthetic"], True)
                self.assertIs(report["prior_verified"], False)
                self.assertIs(report["trading_authority"], False)
                self.assertEqual(report["status"], "suspended")
                reviews = report["reviews"]
                self.assertEqual([r["status"] for r in reviews], ["clear", "suspended", "suspended"])
                for side in ("primary", "secondary"):
                    self.assertEqual([Decimal(r[side]["equity"]) for r in reviews], [20000, 19000, 20500])
                self.assertEqual(report["first_breaches"], {"daily_loss": reviews[1]["compared_at"]})
                self.assertEqual(reviews[-1]["entry_check"], "suspended")
                self.assertEqual(len({r["risk_id"] for r in reviews}), 3)
                self.assertRegex(report["risk_id"], r"^[a-f0-9]{64}$")
                self.assertNotIn(report["risk_id"], identifiers)
                identifiers.add(report["risk_id"])
                self.assertNotIn(self.root.name, json.dumps(report, allow_nan=False))
                self.assertEqual(original, {p: p.read_bytes() for p in paths})

    def test_four_venues_preserve_the_first_paired_loss_without_reconstructing_the_open(self):
        for venue in ("india", "japan", "uk", "us"):
            with self.subTest(venue=venue):
                evidence, book = _demo(self.cli, self.root, venue)
                data = json.loads(book.read_bytes())
                data.update(opening_equity=None, drawdown_bps=500)
                book.write_text(json.dumps(data), encoding="utf8")
                report = self.invoke("review-risk", *_inputs(evidence, book))
                first, second, last = report["reviews"]
                self.assertEqual(first["status"], "withheld")
                self.assertEqual(report["first_breaches"], {"drawdown": second["compared_at"]})
                self.assertEqual(last["status"], "suspended")
                self.assertIsNone(last["primary"]["loss_from_open"])
                self.assertIsNone(last["secondary"]["daily_margin"])
                self.assertNotIn("proposal", last["secondary"])
                breach = report["first_breach_details"]["drawdown"]
                for side in ("primary", "secondary"):
                    self.assertEqual(breach["measurements"][side]["loss"], "1000")
                    observed = report["drawdown_history"][side]
                    self.assertEqual(observed["max_drawdown_pct"], 5)
                    self.assertEqual(observed["worst_at"], second["compared_at"])
                self.assertFalse(report["trading_authority"])

    def test_each_original_prefix_and_full_digest_can_be_pinned_without_changes(self):
        evidence, book = _demo(self.cli, self.root, "uk")
        args = ["review-risk", *_inputs(evidence, book)]
        original = self.invoke(*args)
        source = json.loads(book.read_bytes())
        for count, row in enumerate(original["reviews"], 1):
            partial = self.root / f"prefix-{count}.json"
            partial.write_text(json.dumps(dict(source, snapshots=source["snapshots"][:count])), encoding="utf-8")
            prefix = ["review-risk", *_inputs(evidence, partial)]
            earlier = self.invoke(*prefix)
            pin = earlier["risk_id"]
            self.assertEqual(pin, row["risk_id"])
            self.assertEqual(earlier["reviews"], original["reviews"][:count])
            result = self.invoke(*args, "--prior-risk-id", pin)
            self.assertIs(result["prior_verified"], True)
            self.assertEqual(result["reviews"], original["reviews"])
            self.assertEqual(result["risk_id"], original["risk_id"])
            if count < len(original["reviews"]):
                with self.assertRaises(ValueError):
                    self.invoke(*prefix, "--prior-risk-id", original["risk_id"])
        self.assertEqual(original["risk_id"], original["reviews"][-1]["risk_id"])
        for invalid in ("", "x" * 64, "0" * 63, "0" * 64):
            with (self.subTest(pin=invalid), redirect_stderr(StringIO()),
                  self.assertRaises((ValueError, SystemExit))):
                self.invoke(*args, "--prior-risk-id", invalid)

    def test_orphan_pin_cannot_start_a_server_or_review(self):
        evidence, book = _demo(self.cli, self.root, "us")
        pin = self.invoke("review-risk", *_inputs(evidence, book))["risk_id"]
        with patch("stock_pick_lab.__main__.serve") as start:
            for name in ("review-risk", "serve"):
                with (self.subTest(command=name), redirect_stderr(StringIO()),
                      self.assertRaises((ValueError, SystemExit))):
                    self.invoke(name, "--evidence", str(evidence), "--as-of", "2025-12-31", "--prior-risk-id", pin)
            with self.assertRaises(ValueError):
                self.invoke("serve", *_inputs(evidence, book), "--prior-risk-id", "0" * 64)
            start.assert_not_called()

    def test_demo_refuses_to_overwrite_an_existing_book(self):
        path = self.root / "existing.json"
        sentinel = b"original synthetic file"
        path.write_bytes(sentinel)
        with self.assertRaises((FileExistsError, ValueError)):
            self.invoke("demo", "--market", "japan", "--format", "risk", "--output", str(path))
        self.assertEqual(path.read_bytes(), sentinel)


@unittest.skipUnless(HAS_MCP, "Install the mcp extra to exercise the agent connection")
class AgentRiskTests(unittest.IsolatedAsyncioTestCase):
    async def test_unmatched_fill_withholds_equity_in_both_cli_and_agent(self):
        with TemporaryDirectory() as folder:
            cli, root = parser(), Path(folder)
            evidence, _ = _demo(cli, root, "uk")
            book = root / "restored.json"
            write_risk_demo(book, "uk", sizing=True)
            data = json.loads(book.read_bytes())
            position, = data["positions"]
            position.update(lot_id="held-lot", carried_from="2025-12-30T15:00:00Z")
            receipt = {"lot_id": "held-lot", "source": "decision", "opened_at": position["carried_from"],
                       "received_at": "2025-12-30T15:00:05Z", "quantity": 100,
                       "ticker": position["ticker"], "issuer": position["issuer"]}
            missing = dict(receipt, lot_id="missing-lot", opened_at="2025-12-30T14:00:00Z")
            data["purchase_history"] = {"fills": [receipt, missing], "sales": []}
            book.write_text(json.dumps(data), encoding="utf8")
            args = _inputs(evidence, book)
            expected = run(cli.parse_args(["review-risk", *args]))
            params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertIn("purchase_reconciliation", json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
                self.assertNotIn("missing-lot", json.dumps(expected))
                for row in expected["reviews"]:
                    self.assertIn("purchase_unmatched", row["purchase_reconciliation"]["reasons"])
                    self.assertIsNone(row["primary"])
                    self.assertIsNone(row["joint_quantity"])

    async def test_shared_offer_expiry_survives_cli_and_read_only_agent(self):
        with TemporaryDirectory() as folder:
            cli = parser()
            evidence, book = (Path(folder) / name for name in ("entry.json", "risk.json"))
            for kind, output in (("entry-review", evidence), ("risk-window", book)):
                run(cli.parse_args(["demo", "--market", "uk", "--format", kind, "--output", str(output)]))
            original = [p.read_bytes() for p in (book, evidence)]
            start = _inputs(evidence, book)
            before = run(cli.parse_args(["review-risk", *start]))
            last = before["reviews"][-1]
            deadline = last["proposal_window"]["expires_at"]
            args = [*start, "--risk-at", deadline, "--prior-risk-id", before["risk_id"]]
            expected = run(cli.parse_args(["review-risk", *args]))
            params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                for field in ("proposal_window", "holding_reviews", "checked_at"):
                    self.assertIn(field, json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
                row = result.structuredContent["reviews"][-1]
                self.assertEqual(row["joint_quantity"], last["joint_quantity"])
                self.assertEqual(row["proposal_window"]["status"], "expired")
                self.assertIsNone(row["proposal_window"]["quantity"])
            self.assertEqual(original, [p.read_bytes() for p in (book, evidence)])

    async def test_agent_returns_the_cli_correlation_limit_without_changing_account_values(self):
        with TemporaryDirectory() as folder:
            cli, root = parser(), Path(folder)
            evidence = root / "evidence.json"
            book = root / "correlation.json"
            for kind, path in (("risk-correlation", book), ("evidence", evidence)):
                run(cli.parse_args(["demo", "--format", kind, "--market", "india", "--output", str(path)]))
            args = _inputs(evidence, book)
            control = run(cli.parse_args(["review-risk", *args]))
            data = json.loads(book.read_bytes())
            data["proposal"]["max_abs_correlation_bps"] = 5000
            book.write_text(json.dumps(data), encoding="utf-8")
            original = {p: p.read_bytes() for p in (evidence, book)}
            expected = run(cli.parse_args(["review-risk", *args]))
            params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                for key in ("correlation", "max_abs_correlation_bps", "reference_id", "pairs", "coefficient"):
                    self.assertIn(f'"{key}"', json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
                for row, baseline in zip(result.structuredContent["reviews"], control["reviews"], strict=True):
                    self.assertEqual(row["correlation"]["status"], "limit")
                    self.assertEqual(row["correlation"]["max_abs_correlation_bps"], 5000)
                    pair, = row["correlation"]["pairs"]
                    self.assertEqual(pair["status"], "limit")
                    self.assertEqual(pair["coefficient"], baseline["correlation"]["pairs"][0]["coefficient"])
                    self.assertIn(pair["ticker"] + "/correlation_limit", row["proposal_reasons"])
                    self.assertEqual(row["entry_check"], "proposal_unavailable")
                    self.assertIsNone(row["joint_quantity"])
                    self.assertEqual(row["status"], baseline["status"])
                    for side in ("primary", "secondary"):
                        self.assertEqual(row[side]["equity"], baseline[side]["equity"])
            self.assertEqual(original, {p: p.read_bytes() for p in original})

    async def test_read_only_volume_review_preserves_the_floor_and_missing_reading(self):
        with TemporaryDirectory() as folder:
            cli, root = parser(), Path(folder)
            evidence, _ = _demo(cli, root, "uk")
            book = root / "volume.json"
            write_risk_demo(book, "uk", volume=True)
            original = {p: p.read_bytes() for p in (book, evidence)}
            args = _inputs(evidence, book)
            expected = run(cli.parse_args(["review-risk", *args]))
            params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                self.assertIn('"proposal_volume"', json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
                rows = result.structuredContent["reviews"]
                self.assertEqual([r["joint_quantity"] for r in rows], [None, None, 36])
                self.assertIsNone(rows[0]["proposal_volume"]["primary"])
                self.assertEqual([r["proposal_volume"]["floor"] for r in rows], [1000] * 3)
            self.assertEqual(original, {p: p.read_bytes() for p in original})

    async def test_read_only_sizing_review_preserves_zero_and_unknown(self):
        with TemporaryDirectory() as folder:
            cli, root = parser(), Path(folder)
            evidence, _ = _demo(cli, root, "japan")
            book = root / "sizing.json"
            run(cli.parse_args(["demo", "--market", "japan", "--format", "risk-sizing", "--output", str(book)]))
            data = json.loads(book.read_bytes())
            data["snapshots"][0]["secondary"]["quotes"].pop()
            book.write_text(json.dumps(data), encoding="utf-8")
            args = _inputs(evidence, book)
            expected = run(cli.parse_args(["review-risk", *args]))
            self.assertEqual([r["joint_quantity"] for r in expected["reviews"]], [None, 100, 0])
            params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertIn("joint_quantity", json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertEqual(result.structuredContent, expected)

    async def test_stdio_returns_the_pinned_startup_review_without_reading_client_paths(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        evidence, book = await asyncio.to_thread(lambda: _demo(parser(), root, "uk"))
        args = _inputs(evidence, book)

        async def review():
            raw = await asyncio.to_thread(subprocess.check_output, [*CLI, "review-risk", *args], timeout=60)
            return json.loads(raw)

        unpinned = await review()
        args.extend(["--prior-risk-id", unpinned["reviews"][0]["risk_id"]])
        expected = await review()
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertFalse(tool.annotations.destructiveHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("risk_id", tool.outputSchema["required"])
            for path in (book, evidence):
                path.write_text("{}", encoding="utf-8")
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            # SDK versions may reject or ignore extra fields. They cannot redirect the review.
            attempted = await client.call_tool(tool.name, {"risk_book": str(root / "elsewhere.json"),
                                                           "evidence": str(book), "prior_risk_id": "0" * 64})
            self.assertTrue(attempted.isError or attempted.structuredContent == expected)
            again = await client.call_tool(tool.name, {})
            self.assertEqual(again.structuredContent, expected)
            self.assertEqual([p.read_bytes() for p in (book, evidence)], [b"{}", b"{}"])
