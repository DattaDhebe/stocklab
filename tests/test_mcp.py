"""Exercise the installed MCP SDK against a real Stock Pick Lab stdio process."""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path

HAS_MCP = find_spec("mcp") is not None
if HAS_MCP:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

CLI = [sys.executable, "-m", "stock_pick_lab"]


@unittest.skipUnless(HAS_MCP, "Install the mcp extra to test the agent connection")
class AgentIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        csv = str(Path(directory.name) / "sample prices.csv")
        self.snapshot = ["--data", csv, "--as-of", "2025-12-31", "--benchmark", "INDEX:NIFTY50"]
        subprocess.run([*CLI, "demo", "--output", csv], check=True, stdout=subprocess.PIPE, timeout=30)
        self.expected = json.loads(
            subprocess.check_output([*CLI, "screen", *self.snapshot, "--limit", "3"], timeout=30)
        )

    async def test_tools_over_stdio(self):
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *self.snapshot])
        valid = {
            "market_overview": {},
            "screen_stocks": {"limit": 3},
            "analyze_stock": {"ticker": "NSE:ALPHA"},
            "backtest_picks": {"limit": 3, "horizon": 5, "cost_bps": 20.0},
        }
        invalid = [
            ("screen_stocks", {"limit": 0}),
            ("analyze_stock", {}),
            ("analyze_stock", {"ticker": "XNAS:ALPHA"}),
            ("backtest_picks", {"horizon": 0}),
            ("backtest_picks", {"cost_bps": -1}),
        ]
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                listing = await client.list_tools()
                errors = [await client.call_tool(name, args) for name, args in invalid]
                # A malformed call should leave the session usable.
                replies = {name: await client.call_tool(name, args) for name, args in valid.items()}

        self.assertCountEqual([tool.name for tool in listing.tools], valid)
        for tool in listing.tools:
            self.assertEqual(set(tool.inputSchema["properties"]), set(valid[tool.name]))
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
        for call, result in zip(invalid, errors, strict=True):
            self.assertTrue(result.isError, call)
        decoded = {}
        for name, reply in replies.items():
            self.assertFalse(reply.isError, (name, reply.content))
            payload = json.loads(reply.content[0].text)
            self.assertIsInstance(payload["context"], dict)
            self.assertEqual(payload["context"], self.expected["context"])
            self.assertEqual(payload, reply.structuredContent)
            decoded[name] = payload
        self.assertEqual(decoded["screen_stocks"], self.expected)
        self.assertEqual(decoded["market_overview"]["context"]["data_kind"], "synthetic_or_mixed")
        self.assertEqual(decoded["market_overview"]["watch"], self.expected["watch_count"])
        self.assertEqual(decoded["analyze_stock"]["ticker"], "NSE:ALPHA")
        self.assertGreater(decoded["backtest_picks"]["windows"], 0)
        self.assertEqual(decoded["backtest_picks"]["benchmark"]["ticker"], "INDEX:NIFTY50")
