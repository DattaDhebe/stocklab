"""Exercise the installed MCP SDK against a real Stock Pick Lab stdio process."""

import asyncio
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


class ExitWindowOptionTests(unittest.TestCase):
    def test_require_the_holding_comparison_before_opening_any_sources(self):
        from tests.test_slot_replay import cli

        args = ["--evidence", "unused.json", "--book", "unused", "--study-id", "a" * 64, "--as-of", "2025-12-31"]
        for command in ("serve", "replay-horizons"):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "--hold-review"):
                cli(command, *args, "--exit-windows")
        with self.assertRaisesRegex(ValueError, "--exit-windows"):
            cli("replay-horizons", *args, "--exit-summary")
        enabled = [*args, "--exit-windows", "--hold-review", "--cash-reservations", "--two-stage-cash"]
        with self.assertRaisesRegex(ValueError, "--horizon-replay"):
            cli("serve", *enabled)
        for other in ("benchmark", "cash", "reservation", "qualification", "hold"):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "one summary"):
                cli("replay-horizons", *enabled, "--qualification-history", "--exit-summary", f"--{other}-summary")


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

    async def test_probability_trial_is_read_only_and_separate_from_the_screen(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=45))

        path = Path(self.snapshot[1]).with_name("trial.json")
        await cli("demo", "--format", "trial", "--market", "uk", "--output", str(path))
        raw = path.read_bytes()
        expected = await cli("review-trial", "--manifest", str(path))
        self.assertEqual(expected["exchange"], "XLON")
        self.assertFalse(expected["calibration_verified"])
        self.assertEqual(expected["outer"]["net"]["policy_payoffs"]["zero"], 80)
        self.assertEqual(path.read_bytes(), raw)
        args = [*CLI[1:], "serve", *self.snapshot, "--trial-manifest", str(path)]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, \
                ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            tool = tools["review_trial"]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("evidence_id", tool.outputSchema["required"])
            for field in ("break_even_probability", "policy_payoffs", "wins_lost", "positive_expectancy"):
                self.assertIn(field, json.dumps(tool.outputSchema))
            self.assertEqual(path.read_bytes(), raw)
            path.unlink()
            for _ in range(2):
                result = await client.call_tool("review_trial", {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
            screen = await client.call_tool("screen_stocks", {"limit": 3})
            self.assertEqual(screen.structuredContent, self.expected)
            self.assertFalse(path.exists())

    async def test_archived_ranking_is_fixed_at_startup_and_separate_from_the_screen(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=45))

        path = Path(self.snapshot[1]).with_name("saved ranking.json")
        await cli("demo", "--format", "ranking", "--market", "japan", "--output", str(path))
        raw = path.read_bytes()
        expected = await cli("review-ranking", "--manifest", str(path))
        self.assertEqual(expected["exchange"], "XTKS")
        self.assertEqual(path.read_bytes(), raw)
        args = [*CLI[1:], "serve", *self.snapshot, "--ranking-manifest", str(path)]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, \
                ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            tool = tools["review_ranking"]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("selection_id", tool.outputSchema["required"])
            self.assertIn("model_only_complete", json.dumps(tool.outputSchema))
            for key in ("observed", "unknown_cash_floor_exact", "win_bounds_pct", "win_gap_bounds", "profit_factor",
                        "win_bound_vs_80", "rise_bound_vs_80"):
                self.assertIn(key, json.dumps(tool.outputSchema))
            self.assertIn("win_bounds_pct", tool.description)
            self.assertEqual(path.read_bytes(), raw)
            path.unlink()
            for _ in range(2):
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
            screen = await client.call_tool("screen_stocks", {"limit": 3})
            self.assertEqual(screen.structuredContent, self.expected)
            self.assertFalse(path.exists())

    async def test_entry_checks_and_coverage_filter_match_cli(self):
        from tests.test_entry_reviews import review, tape

        data = tape()
        review(data)
        path = Path(self.snapshot[1]).with_name("review.json")
        path.write_text(json.dumps(data), encoding="utf-8")
        flags = ["--evidence", str(path), "--as-of", data["sessions"][-2]["date"]]
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *flags])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool, = [t for t in (await client.list_tools()).tools if t.name == "pick_stocks"]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertIn("entry_checks", tool.outputSchema["required"])
            self.assertIn("entry_review", tool.outputSchema["$defs"]["Signal"]["required"])
            self.assertTrue({"opens_at", "expires_at", "coverage_expires_at"}
                            <= set(tool.outputSchema["$defs"]["EntryReview"]["required"]))
            expected = json.loads(await asyncio.to_thread(
                subprocess.check_output, [*CLI, "pick-stocks", *flags, "--require-entry-review"], timeout=30))
            result = await client.call_tool(tool.name, {"require_entry_review": True})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            self.assertEqual(expected["entry_checks"]["covered"], 1)
            self.assertTrue((await client.call_tool(tool.name, {"require_entry_review": 1})).isError)
            self.assertIn("extension_checks", tool.outputSchema["properties"])
            limited = await client.call_tool(tool.name, {"limit_extension": True})
            self.assertFalse(limited.isError)
            expected = json.loads(await asyncio.to_thread(
                subprocess.check_output, [*CLI, "pick-stocks", *flags, "--limit-extension"], timeout=30))
            self.assertEqual(limited.structuredContent, expected)
            self.assertTrue(expected["filters"]["limit_extension"])
            self.assertTrue((await client.call_tool(tool.name, {"limit_extension": 1})).isError)

    async def test_exit_windows_match_cli_and_the_saved_holding_review(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=180))

        root = Path(self.snapshot[1]).parent / "orders"
        demo = await cli("demo", "--market", "us", "--format", "slot-replay", "--output", str(root))
        args = ["--book", demo["book"], "--study-id", demo["study_id"], "--selector", "full",
                "--evidence", demo["evidence"], "--as-of", demo["as_of"], "--two-stage-cash",
                "--cash-from", demo["first_signal"], "--release-before", "2025-12-25",
                "--cash-reservations", "--hold-review", "--exit-windows", "--detail-limit", "0"]
        expected = await cli("replay-horizons", *args, "--exit-summary")
        self.assertEqual(expected["kind"], "exit_windows")
        self.assertTrue(expected["synthetic"])
        self.assertFalse(expected["verified_accuracy"])
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args, "--horizon-replay"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            tool = tools["review_exit_windows"]
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertTrue({"holding_id", "coverage", "rolling", "accounts"} <= set(tool.outputSchema["required"]))
            self.assertIn("exit_windows", tools["replay_horizons"].outputSchema["required"])
            Path(demo["evidence"]).write_text("{}")
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            replay = (await client.call_tool("replay_horizons", {})).structuredContent
            self.assertEqual(replay["exit_windows"], expected)
            self.assertEqual(expected["holding_id"], replay["hold_review"]["review_id"])

    async def test_slot_study_compares_ranked_purchases_read_only(self):
        from tests.test_slot_replay import arguments

        args = await asyncio.to_thread(arguments, Path(self.snapshot[1]).parent, "japan")
        flags = [*args, "--slot-study", "--funded-horizons", "--detail-limit", "1"]
        before = Path(args[1])
        def saved():
            return {p: p.read_bytes() for p in before.rglob("*") if p.is_file()}
        original = saved()
        expected = json.loads(await asyncio.to_thread(
            subprocess.check_output, [*CLI, "replay-horizons", *flags], timeout=120))
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *flags, "--horizon-replay"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            self.assertNotIn("review_exit_windows", tools)
            tool = tools["replay_horizons"]
            self.assertNotIn("exit_windows", tool.outputSchema["properties"])
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertIn("slot_review", tool.outputSchema["required"])
            self.assertIn("mark_comparisons", tool.outputSchema["$defs"]["SlotReview"]["required"])
            self.assertIn("cost_comparisons", tool.outputSchema["$defs"]["SlotReview"]["required"])
            self.assertIn("cost_comparisons", tool.description)
            self.assertIn("stress_screen", tool.outputSchema["$defs"]["SlotReview"]["required"])
            self.assertIn("stress_examples", tool.outputSchema["$defs"]["SlotFunding"]["required"])
            self.assertIn("slot_stress", tool.description)
            self.assertIn("slot_stress", expected["funded"]["scenarios"][0])
            self.assertEqual(len(expected["slot_review"]["cost_comparisons"]["settings"]), 2)
            self.assertIn("slot_marks", tool.description)
            self.assertIn("slot_marks", expected["funded"]["scenarios"][0])
            fields = tool.outputSchema["$defs"]["SlotChoices"]["required"]
            self.assertTrue({"membership_dates", "order_only", "replacements"} <= set(fields))
            self.assertIn("gain_rank", tool.description)
            self.assertIn("all", expected["funded"]["slot_screen"]["swing"]["choices"])
            self.assertEqual(tool.inputSchema["properties"], {})
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            self.assertNotIn("horizon_models", result.structuredContent)
        self.assertEqual(original, saved())

    async def test_trade_bar_audit_matches_the_read_only_risk_review(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=90))

        root = Path(self.snapshot[1]).parent
        evidence, risk = root / "market.json", root / "trade prints.json"
        for kind, path in (("risk-trades", risk), ("evidence", evidence)):
            await cli("demo", "--format", kind, "--market", "uk", "--output", str(path))
        original = {path: path.read_bytes() for path in (risk, evidence)}
        inputs = ["--evidence", str(evidence), "--as-of", "2025-12-31", "--risk-book", str(risk)]
        report = await cli("review-risk", *inputs)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *inputs])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool, = [t for t in (await client.list_tools()).tools if t.name == "review_risk"]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn('"trade_audit"', json.dumps(tool.outputSchema))
            self.assertIn("first_breach_details", tool.outputSchema["required"])
            self.assertIn("drawdown_history", tool.outputSchema["required"])
            self.assertIn("opening_equity_missing", tool.description)
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, report)
            first, forming, final = result.structuredContent["reviews"]
            self.assertEqual(first["trade_audit"], {"retained": 2, "checked": 1, "pending": 1,
                                                    "forming": 0, "conflicts": 0})
            self.assertEqual(forming["trade_audit"]["forming"], 1)
            self.assertEqual(forming["trade_audit"]["pending"], 1)
            self.assertEqual([r["status"] for r in (first, forming, final)], ["clear", "clear", "withheld"])
            self.assertGreater(first["joint_quantity"], 0)
            self.assertGreater(forming["joint_quantity"], 0)
            self.assertIsNone(final["joint_quantity"])
            self.assertEqual(final["trade_audit"]["pending"], 0)
            self.assertEqual(final["trade_audit"]["conflicts"], 1)
            self.assertTrue(any(reason.endswith("/primary_size_above_volume") for reason in final["reasons"]))
            self.assertFalse(result.structuredContent["first_breaches"])
            for side in ("primary", "secondary"):
                self.assertIn("equity", final[side])
        self.assertEqual(original, {path: path.read_bytes() for path in original})

    async def test_declared_listing_aliases_match_cli_in_the_startup_snapshot(self):
        from tests.test_outcome_aliases import bundle, receipt
        from tests.test_outcome_links import at, paired_sale

        path = Path(self.snapshot[1]).with_name("restored sales.json")
        data = bundle(paired_sale(issuer="FIRM"), links=[receipt(trained_at=at(18))])
        path.write_text(json.dumps(data), encoding="utf8")
        original = path.read_bytes()
        expected = json.loads(await asyncio.to_thread(
            subprocess.check_output, [*CLI, "review-outcomes", "--input", str(path)], timeout=30))
        self.assertEqual(expected["aliases"], {"declared": 1, "outcomes": 0, "receipts": 1})
        self.assertEqual(expected["training_uses"], 1)
        args = [*CLI[1:], "serve", *self.snapshot, "--outcomes", str(path)]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, \
                ClientSession(*streams) as client:
            await client.initialize()
            tool = next(t for t in (await client.list_tools()).tools if t.name == "review_outcomes")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertTrue({"format", "timing", "aliases"} <= set(tool.outputSchema["required"]))
            self.assertEqual(tool.outputSchema["properties"]["format"]["const"], 3)
            self.assertEqual(set(tool.outputSchema["$defs"]["OutcomeAliases"]["required"]),
                             {"declared", "outcomes", "receipts"})
            self.assertIn("aliases", tool.description)
            self.assertEqual(path.read_bytes(), original)
            path.unlink()
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            screen = await client.call_tool("screen_stocks", {"limit": 3})
            self.assertEqual(screen.structuredContent, self.expected)
            self.assertFalse(path.exists())

    async def test_incomplete_holding_and_paired_outcome_clocks_match_cli(self):
        from tests.test_outcome_links import link, paired_book, paired_sale

        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=90))

        root = Path(self.snapshot[1]).parent
        evidence, risk, sales = (root / name for name in ("market.json", "sizing.json", "outcomes.json"))
        for sample, file in (("evidence", evidence), ("risk-sizing", risk)):
            await cli("demo", "--format", sample, "--market", "uk", "--output", str(file))
        account = json.loads(risk.read_bytes())
        account["positions"][0]["entry_cost"] = None
        risk.write_text(json.dumps(account), encoding="utf8")
        receipt = link(trained_at="2025-01-08T10:00:00Z", ranking_zone="America/New_York")
        sales.write_text(json.dumps(paired_book(paired_sale(issuer="A"), receipts=[receipt])), encoding="utf8")
        original = {p: p.read_bytes() for p in (evidence, risk, sales)}
        inputs = ["--evidence", str(evidence), "--as-of", "2025-12-31", "--risk-book", str(risk)]
        expected = {"review_risk": await cli("review-risk", *inputs),
                    "review_outcomes": await cli("review-outcomes", "--input", str(sales))}
        self.assertTrue(expected["review_risk"]["reviews"][0]["missing_holding_fields"])
        self.assertIsNone(expected["review_risk"]["reviews"][0]["joint_quantity"])
        self.assertEqual(expected["review_outcomes"]["timing"]["delayed_by_costs"], 1)
        args = [*CLI[1:], "serve", *inputs, "--outcomes", str(sales)]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, ClientSession(
                *streams) as client:
            await client.initialize()
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            self.assertIn("timing", tools["review_outcomes"].outputSchema["required"])
            self.assertIn("missing_holding_fields", json.dumps(tools["review_risk"].outputSchema))
            for name, report in expected.items():
                self.assertTrue(tools[name].annotations.readOnlyHint)
                self.assertEqual(tools[name].inputSchema["properties"], {})
                result = await client.call_tool(name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, report)
        self.assertEqual(original, {p: p.read_bytes() for p in original})

    async def test_breadth_and_separate_historical_outcomes_match_cli(self):
        from tests.test_outcome_links import book, sale

        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=90))

        root = Path(self.snapshot[1]).parent
        demo = await cli("demo", "--format", "horizon-replay", "--market", "india", "--output", str(root / "study"))
        file = root / "separate.json"
        file.write_text(json.dumps(book(sale(issuer="A"))), encoding="utf8")
        inputs = ["--evidence", demo["evidence"], "--selector", "full", "--as-of", demo["as_of"]]
        history = ["--book", demo["book"], "--study-id", demo["study_id"]]
        report = await cli("replay-horizons", *inputs, *history, "--breadth-gap")
        self.assertNotIn("funded", report)
        expected = {
            "review_outcomes": await cli("review-outcomes", "--input", str(file)),
            "replay_horizons": report,
            "market_overview": await cli("overview", *inputs, "--breadth-context"),
            "pick_stocks": await cli("pick-stocks", *inputs, *history, "--breadth-context"),
        }
        args = [*CLI[1:], "serve", *inputs, *history, "--outcomes", str(file), "--horizon-replay",
                "--breadth-gap", "--breadth-context"]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, ClientSession(
                *streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            self.assertFalse(tools["review_outcomes"].inputSchema["properties"])
            self.assertIn("breadth_history", tools["replay_horizons"].outputSchema["required"])
            self.assertIn("prior_breadth", tools["pick_stocks"].outputSchema["required"])
            file.write_text("{}", encoding="utf8")
            for key, report in expected.items():
                self.assertTrue(tools[key].annotations.readOnlyHint)
                result = await client.call_tool(key, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, report)

    async def test_read_only_market_conditions_and_historical_review(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=90))

        root = Path(self.snapshot[1]).parent / "market"
        data = await cli("demo", "--format", "market-replay", "--output", str(root), "--market", "japan")
        inputs = ["--evidence", data["evidence"], "--as-of", data["as_of"], "--selector", "full"]
        history = ["--book", data["book"], "--study-id", data["study_id"]]
        flags = ["--funded-horizons", "--market-filter", "--detail-limit", "0"]
        reports = {
            "replay_horizons": await cli("replay-horizons", *inputs, *history, *flags),
            "market_overview": await cli("overview", *inputs, "--market-context"),
            "pick_stocks": await cli("pick-stocks", *inputs, *history, "--market-context"),
        }
        args = [*CLI[1:], "serve", *inputs, *history, "--market-context", "--horizon-replay", *flags]
        async with stdio_client(StdioServerParameters(command=CLI[0], args=args)) as streams, ClientSession(
                *streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            for name, expected in reports.items():
                self.assertTrue(tools[name].annotations.readOnlyHint)
                key = "market_review" if name == "replay_horizons" else "market_conditions"
                self.assertIn(key, tools[name].outputSchema["required"])
                result = await client.call_tool(name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)

    async def test_tools_over_stdio(self):
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *self.snapshot])
        valid = {
            "data_health": {},
            "explain_rejection": {"ticker": "NSE:SPL_FALL"},
            "compare_strategies": {"cost_bps": 20, "capital": 100000},
            "paper_plan": {"ticker": "NSE:ALPHA", "cost_bps": 20, "capital": 100000,
                           "gross_move_pct": 0.4},
            "evaluate_forward": {},
            "market_overview": {},
            "screen_stocks": {"limit": 3},
            "pick_stocks": {"ticker": "NSE:ALPHA", "limit": 3, "direction": "any",
                            "basis": "combined", "change": "any", "updated": "any", "previous_direction": "any",
                            "prior_accuracy": "any", "prior_result": "any",
                            "prior_sale": "any", "prior_sale_accuracy": "any", "prior_profit_accuracy": "any",
                            "horizon": "any", "horizon_filter": "any", "feedback_filter": "any",
                            "order_size": None, "affordable_first": True, "keep_slots": None,
                            "require_entry_review": False, "limit_extension": False,
                            "sector_review": "any", "call_filter": "any", "rsi_trend": "any",
                            "profit_filter": "any", "min_profit_probability": None, "max_stop_sigma": 4.0,
                            "news_days": 7, "report_days": 90, "compare_sessions": 5, "gross_move_pct": .4,
                            "min_rise_probability": 0.5, "reward_risk": 2, "cost_bps": 20, "capital": 100000},
            "analyze_stock": {"ticker": "NSE:ALPHA"},
            "backtest_picks": {"limit": 3, "horizon": 5, "cost_bps": 20.0},
        }
        invalid = [
            ("screen_stocks", {"limit": True}),
            ("compare_strategies", {"cost_bps": False}),
            ("paper_plan", {"ticker": "NSE:ALPHA", "capital": True}),
            ("paper_plan", {"ticker": "NSE:ALPHA", "gross_move_pct": True}),
            ("paper_plan", {"ticker": "NSE:ALPHA", "gross_move_pct": -100}),
            ("screen_stocks", {"limit": 0}),
            ("pick_stocks", {"compare_sessions": True}),
            ("pick_stocks", {"min_profit_probability": True}),
            ("pick_stocks", {"max_stop_sigma": True}),
            ("pick_stocks", {"profit_filter": "kept"}),
            ("pick_stocks", {"call_filter": "called"}),
            ("pick_stocks", {"rsi_trend": "buy"}),
            ("pick_stocks", {"affordable_first": 1}),
            ("pick_stocks", {"require_entry_review": True}),
            ("pick_stocks", {"limit_extension": "false"}),
            ("pick_stocks", {"affordable_first": True, "keep_slots": ["bad"]}),
            ("pick_stocks", {"feedback_filter": "trade"}),
            ("pick_stocks", {"feedback_filter": "reviewed", "horizon": "swing"}),
            ("pick_stocks", {"order_size": 10, "horizon": "swing"}),
            ("pick_stocks", {"prior_sale": "rise_no_win"}),
            ("pick_stocks", {"horizon": "swing"}),
            ("pick_stocks", {"sector_review": "approved"}),
            ("pick_stocks", {"horizon_filter": "kept"}),
            ("pick_stocks", {"prior_profit_accuracy": "correct"}),
            ("pick_stocks", {"prior_sale_accuracy": "incorrect"}),
            ("pick_stocks", {"reward_risk": 0}),
            ("pick_stocks", {"gross_move_pct": -100}),
            ("pick_stocks", {"direction": "buy"}),
            ("analyze_stock", {}),
            ("analyze_stock", {"ticker": "XNAS:ALPHA"}),
            ("backtest_picks", {"horizon": 0}),
            ("backtest_picks", {"cost_bps": -1}),
        ]
        async with (
            stdio_client(params) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=30)) as client,
        ):
            await client.initialize()
            listing = await client.list_tools()
            errors = [await client.call_tool(name, args) for name, args in invalid]
            # A malformed call should leave the session usable.
            replies = {name: await client.call_tool(name, args) for name, args in valid.items()}

        self.assertCountEqual([tool.name for tool in listing.tools], valid)
        for tool in listing.tools:
            self.assertEqual(set(tool.inputSchema["properties"]), set(valid[tool.name]))
            self.assertIn("context", tool.outputSchema["required"])
            self.assertGreaterEqual(len(tool.outputSchema["required"]), 2)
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
        self.assertFalse(decoded["pick_stocks"]["affordability"]["shared_capital"])
        self.assertEqual(decoded["evaluate_forward"]["status"], "unavailable")
        self.assertFalse(decoded["evaluate_forward"]["verified_accuracy"])
        self.assertEqual(decoded["evaluate_forward"]["diagnostic_status"], "unavailable")
        self.assertIsNone(decoded["evaluate_forward"]["capture_timing"])
        self.assertEqual(decoded["evaluate_forward"]["diagnostic_blockers"], ["no_snapshot"])
        self.assertTrue(decoded["explain_rejection"]["rejected"])
        self.assertFalse(decoded["compare_strategies"]["verified_accuracy"])
        self.assertEqual(decoded["compare_strategies"]["decision_coverage"]["dates_with_gaps"], 0)
        self.assertIn("cost_sensitivity", decoded["paper_plan"])
        self.assertFalse(decoded["data_health"]["feed_verified"])
        for name, args in valid.items():
            if name in {"compare_strategies", "paper_plan", "data_health", "explain_rejection", "pick_stocks"}:
                flags = []
                for k, v in args.items():
                    # False is the default for CLI switches with no argument.
                    if v is not None and v is not False:
                        flags.append(f"--{k.replace('_', '-')}")
                        if v is not True:
                            flags.append(str(v))
                cli = [*CLI, name.replace("_", "-"), *self.snapshot, *flags]
                raw = await asyncio.to_thread(subprocess.check_output, cli, timeout=30)
                self.assertEqual(decoded[name], json.loads(raw))
        self.assertEqual(decoded["market_overview"]["context"]["data_kind"], "synthetic_or_mixed")
        self.assertEqual(decoded["market_overview"]["watch"], self.expected["watch_count"])
        self.assertEqual(decoded["analyze_stock"]["ticker"], "NSE:ALPHA")
        self.assertGreater(decoded["backtest_picks"]["windows"], 0)
        self.assertEqual(decoded["backtest_picks"]["benchmark"]["ticker"], "INDEX:NIFTY50")

    async def test_forecast_comparison_stays_bound_to_the_original_book(self):
        folder = Path(self.snapshot[1]).parent / "forecasts"
        info = json.loads(await asyncio.to_thread(subprocess.check_output, [
            *CLI, "demo", "--format", "forecasts", "--output", str(folder), "--market", "us"
        ], timeout=45))
        args = ["--as-of", "2025-12-24", "--evidence", info["evidence"], "--selector", "full",
                "--book", info["book"], "--study-id", info["study_id"]]
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            query = {"ticker": "XNAS:SPL_THIN", "basis": "forecast"}
            first = await client.call_tool("pick_stocks", query)
            self.assertFalse(first.isError)
            pick, = first.structuredContent["matches"]
            self.assertEqual(first.structuredContent["forecast_implementation"],
                             json.loads((Path(info["book"]) / "plan.study.json").read_bytes())["implementation"])
            self.assertEqual(pick["forecast_change_pp"], -20)
            calendar = first.structuredContent["forecast_calendar"]
            self.assertEqual(calendar["supplied_sessions"], 5)
            self.assertTrue(calendar["horizons"]["direction"]["registered"])
            self.assertFalse(calendar["horizons"]["swing"]["registered"])
            self.assertEqual(calendar["entry"]["date"], "2025-12-25")
            self.assertEqual(pick["current"]["direction"], "non_rise")
            self.assertEqual(pick["call_change"], "removed")
            removed = await client.call_tool("pick_stocks", {"call_filter": "removed"})
            self.assertFalse(removed.isError)
            self.assertIn(pick["ticker"], [row["ticker"] for row in removed.structuredContent["matches"]])
            self.assertIsNone(pick["current"]["levels"])
            self.assertFalse(pick["track_record"]["verified_accuracy"])
            past = await client.call_tool("pick_stocks", {"prior_accuracy": "correct", "prior_result": "win"})
            self.assertFalse(past.isError)
            winner, = past.structuredContent["matches"]
            self.assertEqual(winner["ticker"], "XNAS:SPL_TURN")
            self.assertEqual(winner["last_mature"]["signal_date"], "2025-12-17")
            self.assertGreater(winner["last_mature"]["normal"]["net_pnl"], 0)
            self.assertIsNotNone(pick["previous"]["levels"]["scenarios"])
            (Path(info["book"]) / "plan.study.json").write_text("{}")
            # SDK versions may reject or ignore undeclared options. They cannot redirect a query.
            attempted = await client.call_tool("pick_stocks", {**query, "book": "other"})
            self.assertTrue(attempted.isError or attempted.structuredContent == first.structuredContent)
            again = await client.call_tool("pick_stocks", query)
            self.assertEqual(first.structuredContent, again.structuredContent)

    async def test_profit_filters_compare_only_the_model_bound_at_startup(self):
        folder = Path(self.snapshot[1]).parent / "profit"
        demo = json.loads(await asyncio.to_thread(subprocess.check_output, [
            *CLI, "demo", "--format", "joint", "--market", "us", "--output", str(folder)
        ], timeout=45))
        args = ["--as-of", "2025-12-24", "--evidence", demo["evidence"], "--selector", "full",
                "--book", demo["book"], "--study-id", demo["study_id"]]
        server = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            query = {"profit_filter": "kept", "min_profit_probability": .5}
            response = await client.call_tool("pick_stocks", query)
            self.assertFalse(response.isError)
            cli = [*CLI, "pick-stocks", *args, "--profit-filter", "kept", "--min-profit-probability", ".5"]
            expected = json.loads(await asyncio.to_thread(subprocess.check_output, cli, timeout=30))
            self.assertEqual(response.structuredContent, expected)
            self.assertGreater(expected["matched"], 0)
            for match in expected["matches"]:
                item = match["current"]["forecast"]
                self.assertLessEqual(item["original_rank"], 3)
                self.assertGreater(item["profit_probability"], expected["profit_reference"]["profit_prior"])
                self.assertTrue(item["kept_for_funding"])
            excluded = await client.call_tool("pick_stocks", {"profit_filter": "joint_removed"})
            self.assertFalse(excluded.isError)
            by_ticker = {m["ticker"]: m["current"]["forecast"] for m in excluded.structuredContent["matches"]}
            self.assertFalse(by_ticker["XNAS:SPL_THIN"]["kept_for_joint"])
            self.assertTrue(by_ticker["XNAS:SPL_THIN"]["kept_for_funding"])
            grades = {"prior_sale": "rise_win", "prior_sale_accuracy": "correct", "prior_profit_accuracy": "incorrect"}
            reply = await client.call_tool("pick_stocks", grades)
            self.assertFalse(reply.isError)
            cli = [*CLI, "pick-stocks", *args, "--prior-sale", "rise_win", "--prior-sale-accuracy", "correct",
                   "--prior-profit-accuracy", "incorrect"]
            expected = json.loads(await asyncio.to_thread(subprocess.check_output, cli, timeout=30))
            self.assertEqual(reply.structuredContent, expected)
            self.assertEqual([r["ticker"] for r in expected["matches"]], ["XNAS:SPL_TURN"])
            invalid = await client.call_tool("pick_stocks", {"profit_filter": "buy"})
            self.assertTrue(invalid.isError)

    async def test_horizons_and_quote_checks_match_cli_and_read_only_startup(self):
        folder = Path(self.snapshot[1]).parent

        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=40))

        demo = await cli("demo", "--format", "horizons", "--market", "uk", "--output", str(folder / "trial"))
        inputs = ["--evidence", demo["evidence"], "--selector", "full", "--book", demo["book"],
                  "--study-id", demo["study_id"], "--as-of", "2025-12-24"]
        server = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *inputs])
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            query = {"horizon": "positional", "horizon_filter": "disagree"}
            reply = await client.call_tool("pick_stocks", query)
            self.assertFalse(reply.isError)
            expected = await cli("pick-stocks", *inputs, "--horizon", "positional", "--horizon-filter", "disagree")
            self.assertEqual(reply.structuredContent, expected)
            self.assertGreater(expected["matched"], 0)
            self.assertLessEqual(expected["matched"], 3)

        quotes = folder / "pair.quotes.json"
        await cli("demo", "--format", "quotes", "--market", "uk", "--output", str(quotes))
        input_file = folder / "review.evidence.json"
        data = json.loads(Path(demo["evidence"]).read_bytes())
        listing = next(r for r in data["listings"] if r["ticker"] == "XLON:SPL_WAVE")
        data["sector_reviews"] = [{
            "ticker": listing["ticker"], "issuer": listing["issuer"], "sector": "transport",
            "received_at": data["sessions"][-2]["decision"], "reviewed_at": data["sessions"][-1]["decision"],
            "expires_at": "2026-01-31T12:00:00Z",
        }]
        input_file.write_text(json.dumps(data))
        inputs = ["--evidence", str(input_file), "--selector", "full", "--quotes", str(quotes),
                  "--as-of", demo["as_of"]]
        expected = await cli("analyze", *inputs, "--ticker", "XLON:SPL_WAVE")
        health = await cli("data-health", *inputs)
        reviewed = await cli("pick-stocks", *inputs, "--sector-review", "current")
        server = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *inputs])
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            quotes.write_text("{}")
            detail = await client.call_tool("analyze_stock", {"ticker": "XLON:SPL_WAVE"})
            self.assertFalse(detail.isError)
            self.assertEqual(detail.structuredContent, expected)
            self.assertEqual(expected["quote_observation"]["status"], "discrepancy")
            status = await client.call_tool("data_health", {})
            self.assertEqual(status.structuredContent, health)
            picks = await client.call_tool("pick_stocks", {"sector_review": "current"})
            self.assertEqual(picks.structuredContent, reviewed)
            pick, = reviewed["matches"]
            self.assertEqual(pick["current"]["sector"], "transport")
            self.assertEqual(pick["previous"]["sector_review"], "pending")
            self.assertEqual(pick["quote_observation"]["status"], "discrepancy")

    async def test_paper_sale_audit_is_read_only_and_fixed_at_startup(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent
        book, prices = folder / "paper.json", folder / "prices.json"
        for kind, path in (("sales", book), ("evidence", prices)):
            await cli("demo", "--market", "uk", "--format", kind, "--output", str(path))
        args = ["--evidence", str(prices), "--as-of", "2025-12-31", "--paper-sales", str(book), "--sales-limit", "1"]
        expected = await cli("review-sales", *args)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            self.assertEqual(len(tools), 11)
            tool = next(t for t in tools if t.name == "review_sales")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("economic", tool.outputSchema["required"])
            book.write_text("{}")
            prices.write_text("{}")
            response = await client.call_tool("review_sales", {})
            self.assertEqual(response.structuredContent, expected)
            self.assertEqual(expected["details_omitted"], 3)
            self.assertEqual(expected["economic"]["breakeven"], 1)

    async def test_chain_reports_reconcile_positions_at_startup(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent
        book, prices = folder / "chain.json", folder / "prices.json"
        for kind, path in (("sale-chain", book), ("evidence", prices)):
            await cli("demo", "--market", "us", "--format", kind, "--output", str(path))
        args = ["--evidence", str(prices), "--as-of", "2025-12-31", "--paper-sales", str(book)]
        expected = await cli("review-sales", *args)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            book.write_text("{}")
            response = await client.call_tool("review_sales", {})
            self.assertEqual(response.structuredContent, expected)
            self.assertEqual(expected["chain"]["matched_sales"], 3)
            self.assertEqual(expected["chain"]["disputed_sales"], 1)

    async def test_feedback_picker_uses_original_projections_even_without_report_details(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent / "calls"
        demo = await cli("demo", "--format", "horizon-replay", "--market", "uk", "--output", str(folder))
        args = ["--evidence", demo["evidence"], "--as-of", demo["last_signal"], "--selector", "full",
                "--book", demo["book"], "--study-id", demo["study_id"]]
        expected = await cli("pick-stocks", *args, "--horizon", "swing", "--feedback-filter", "reviewed",
                             "--order-size", "100")
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args, "--horizon-replay",
                                                           "--positive-feedback", "--quantity-model", "--detail-limit", "0"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            Path(demo["evidence"]).write_text("{}")
            (Path(demo["book"]) / "plan.study.json").write_text("{}")
            request = {"horizon": "swing", "feedback_filter": "reviewed", "order_size": 100}
            response = await client.call_tool("pick_stocks", request)
            self.assertFalse(response.isError)
            self.assertEqual(response.structuredContent, expected)
            self.assertGreater(expected["matched"], 0)
            report = (await client.call_tool("replay_horizons", {})).structuredContent
            self.assertNotIn("profit_review", report)
            self.assertNotIn("release_review", report)
            self.assertNotIn("rank_review", report)
            self.assertEqual(report["evidence_id"], expected["feedback_replay_id"])
            self.assertEqual(report["evidence_id"], expected["quantity_replay_id"])
            self.assertEqual(report["quantity_review"]["unknown"], 11)
            for invalid in (False, -10, 0, 2**31, 1.5):
                rejected = await client.call_tool("pick_stocks", dict(request, order_size=invalid))
                self.assertTrue(rejected.isError)
            self.assertEqual(report["swing"]["positive_feedback"]["last_projections"], [])

    async def test_linked_sales_keep_the_startup_forecasts_and_receipts(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent / "linked"
        demo = await cli("demo", "--format", "forecast-sales", "--market", "japan", "--output", str(folder))
        args = ["--evidence", demo["evidence"], "--as-of", demo["as_of"], "--selector", "full",
                "--book", demo["book"], "--study-id", demo["study_id"], "--paper-sales", demo["paper_sales"]]
        expected = await cli("review-sales", *args)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool = next(t for t in (await client.list_tools()).tools if t.name == "review_sales")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("decisions", tool.outputSchema["required"])
            Path(demo["paper_sales"]).write_text("{}")
            (Path(demo["book"]) / "plan.study.json").write_text("{}")
            result = await client.call_tool("review_sales", {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            self.assertEqual(expected["decisions"]["linked_lots"], 2)
            self.assertEqual(expected["decisions"]["disputed_lots"], 2)

    async def test_five_session_review_is_read_only_and_keeps_the_startup_book(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent / "five"
        demo = await cli("demo", "--format", "forecasts", "--market", "japan", "--output", str(folder))
        args = ["--evidence", demo["evidence"], "--as-of", "2025-12-31", "--selector", "full",
                "--book", demo["book"], "--study-id", demo["study_id"], "--window-limit", "1"]
        expected = await cli("review-forecasts", *args)
        self.assertEqual(len(expected["window_audit"]["windows"]), 1)
        capacity = await cli("forecast-capacity", *args[:-2], "--free-bytes", "99999")
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args, "--forecast-review",
                                                            "--forecast-capacity"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool = next(t for t in (await client.list_tools()).tools if t.name == "review_forecasts")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("window_audit", tool.outputSchema["required"])
            self.assertIn("due_date_comparison", tool.outputSchema["required"])
            self.assertIn("outcome_revisions", tool.outputSchema["required"])
            for field in ("assignment_continuity", "assignment_from", "distinct_assignments", "unknown_places"):
                self.assertIn(field, json.dumps(tool.outputSchema))
            self.assertIn("due_date_outcomes", json.dumps(tool.outputSchema))
            self.assertIn("due_date_comparison", tool.description)
            for field in ("continuity", "listing_continuity", "issuer_outcomes", "omit_one_win_rate_range_pct"):
                self.assertIn(field, json.dumps(tool.outputSchema))
            self.assertIn("issuer_outcomes", tool.description)
            self.assertIsNotNone(expected["window_audit"]["windows"][0]["continuity"])
            Path(demo["evidence"]).write_text("{}")
            (Path(demo["book"]) / "plan.study.json").write_text("{}")
            result = await client.call_tool(tool.name, {})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            saved = await client.call_tool("forecast_capacity", {"free_bytes": 99999})
            self.assertEqual(saved.structuredContent, capacity)
            self.assertEqual(capacity["reservation_set_id"], expected["reservation_set_id"])
            self.assertTrue((await client.call_tool("forecast_capacity", {"windows": 1})).isError)

    async def test_plan_capacity_without_loading_a_book_or_accepting_client_paths(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        path = Path(self.snapshot[1]).parent / "schedule.json"
        await cli("demo", "--format", "evidence", "--market", "uk", "--output", str(path))
        args = ["--evidence", str(path), "--as-of", "2025-06-30", "--selector", "full"]
        plan = ("forecast-capacity", *args, "--windows", "40", "--cadence", "1",
                "--reservation-bytes", "30000", "--source-bytes", "200", "--free-bytes", "250000")
        expected = await cli(*plan)
        capture = await cli(*plan, "--source-metadata-bytes", "50", "--source-scratch-bytes", "5000")
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args, "--forecast-capacity"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool = next(t for t in (await client.list_tools()).tools if t.name == "forecast_capacity")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertNotIn("book", tool.inputSchema["properties"])
            self.assertIn("projection_id", tool.outputSchema["required"])
            path.write_text("{}")
            options = {"windows": 40, "cadence": 1, "reservation_bytes": 30000, "source_bytes": 200,
                       "free_bytes": 250000}
            result = await client.call_tool(tool.name, options)
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, expected)
            projected = await client.call_tool(tool.name, {**options, "source_metadata_bytes": 50,
                                                           "source_scratch_bytes": 5000})
            self.assertFalse(projected.isError)
            self.assertEqual(projected.structuredContent, capture)
            self.assertEqual(capture["projection"]["source_peak_bytes"],
                             capture["projection"]["source_sessions"] * 250 + 5000)
            self.assertEqual(capture["projection"]["blocked_by"], ["book_space", "source_scratch_space"])
            self.assertEqual(capture["projection"]["source_shortfall_bytes"], 86)
            self.assertEqual(expected["horizons"]["positional"]["with_terminal"], 7)
            self.assertEqual(capture["horizons"]["positional"]["with_terminal"], 0)
            self.assertTrue((await client.call_tool(tool.name, {**options, "source_scratch_bytes": -1})).isError)
            self.assertLess(expected["schedule"]["additional"], 40)
            higher = await client.call_tool(tool.name, {**options, "free_bytes": 500000})
            self.assertGreater(higher.structuredContent["schedule"]["additional"], expected["schedule"]["additional"])
            self.assertTrue((await client.call_tool(tool.name, {**options, "free_bytes": True})).isError)
            self.assertEqual((await client.call_tool(tool.name, options)).structuredContent, expected)

    async def test_historical_horizon_tool_is_opt_in_and_only_uses_the_startup_book(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=60))

        folder = Path(self.snapshot[1]).parent / "history"
        demo = await cli("demo", "--format", "horizon-replay", "--market", "india", "--output", str(folder))
        args = ["--evidence", demo["evidence"], "--as-of", demo["as_of"], "--selector", "full",
                "--book", demo["book"], "--study-id", demo["study_id"], "--detail-limit", "1"]
        reports = await cli("review-reactions", *args[:6], "--reaction-limit", "1")
        disabled = await asyncio.to_thread(subprocess.run, [*CLI, "serve", *args[:6], "--profit-review"],
                                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        self.assertEqual(disabled.returncode, 2)
        self.assertIn("--horizon-replay", json.loads(disabled.stderr)["error"])
        args.extend(["--funded-horizons", "--peer-momentum", "--recover-sales", "--rsi-momentum",
                     "--retry-after-receipt", "--positive-feedback", "--quantity-model", "--opening-cap",
                     "--forecast-deviation", "--training-spacing", "--gross-correction", "--order-review",
                     "--account-dependence", "--stop-correction", "--recency", "--profit-review",
                     "--release-before", "2025-09-14", "--rank-review", "--paired-orders"])
        expected = await cli("replay-horizons", *args)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args, "--horizon-replay",
                                                           "--reactions", "--reaction-limit", "1"])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            self.assertEqual(len(tools), 13)
            benchmarks = next(t for t in tools if t.name == "review_benchmarks")
            self.assertTrue(benchmarks.annotations.readOnlyHint)
            self.assertEqual(benchmarks.inputSchema["properties"], {})
            reactions = next(t for t in tools if t.name == "review_reactions")
            self.assertTrue(reactions.annotations.readOnlyHint)
            self.assertFalse(reactions.annotations.openWorldHint)
            self.assertEqual(reactions.inputSchema["properties"], {})
            self.assertIn("available", reactions.outputSchema["required"])
            self.assertIn("peer_momentum", expected["swing"])
            self.assertIn("rsi_momentum", expected["swing"])
            self.assertIn("positive_feedback", expected["swing"])
            self.assertIn("feedback_review", expected)
            self.assertIn("winner_capture", next(t.description for t in tools if t.name == "replay_horizons"))
            for horizon in ("swing", "positional"):
                sample = expected[horizon]["positive_feedback"]["comparison"]
                for cost in ("normal", "doubled"):
                    capture = sample[cost]["winner_capture"]
                    self.assertEqual(sum(v["offers"] for v in capture["by_decision"].values()), sample["mature"])
                    self.assertEqual(capture["eligible_wins"], sample[cost]["annual_positive"]["wins"])
            self.assertIn("forecast_deviation", expected["positional"])
            self.assertEqual(expected["deviation_review"]["unknown"], 12)
            self.assertIn("deviation_matches", expected["funded"]["scenarios"][0])
            self.assertEqual(expected["spacing_review"]["unknown"], 12)
            self.assertEqual(expected["gross_review"]["unknown"], 10)
            self.assertEqual(expected["stop_review"]["unknown"], 16)
            self.assertEqual(expected["recency_review"]["unknown"], 12)
            self.assertIn("recent", expected["funded"]["scenarios"][0]["recency_matches"])
            self.assertIn("gross_correction", expected["swing"])
            self.assertTrue(all(s["order_review"]["gross_fit"]["reconciled"]
                                for s in expected["funded"]["scenarios"]))
            self.assertIn("training_spacing", expected["positional"])
            self.assertIn("spacing_matches", expected["funded"]["scenarios"][0])
            self.assertIn("single_report", reports["available"]["sentiment"]["follow_ups"]["5"])
            self.assertIn("quantity_audit", expected["funded"]["scenarios"][0])
            self.assertIn("quantity_review", expected)
            self.assertEqual(expected["opening_review"]["unknown"], 8)
            self.assertIn("opening_audit", expected["funded"]["scenarios"][0])
            self.assertIn("capped_vs_refit", expected["funded"]["scenarios"][0])
            self.assertIn("funded_matches", expected["funded"]["scenarios"][0])
            self.assertTrue(expected["retry_after_receipt"])
            self.assertIn("rsi_vs_refit", expected["funded"]["scenarios"][0])
            self.assertIn("recovery", expected["positional"])
            self.assertIn("refit_vs_confirmed", expected["funded"]["scenarios"][0])
            tool = next(t for t in tools if t.name == "replay_horizons")
            self.assertIn("funded", tool.outputSchema["required"])
            self.assertIn("account_dependence", json.dumps(tool.outputSchema))
            self.assertIn("lot_comparison", json.dumps(tool.outputSchema))
            self.assertIn("subsequent_change", json.dumps(tool.outputSchema))
            for scenario in expected["funded"]["scenarios"]:
                self.assertEqual(set(scenario["lot_comparison"]), {"original", "confirmed", "spaced"})
                for name, pair in scenario["lot_comparison"].items():
                    self.assertEqual(pair["effect"] is not None,
                                     scenario[name]["complete"] and pair["filtered"]["complete"])
            self.assertIn("stop_review", tool.outputSchema["required"])
            self.assertIn("recency_review", tool.outputSchema["required"])
            self.assertIn("profit_review", tool.outputSchema["required"])
            self.assertIn("release_review", tool.outputSchema["required"])
            self.assertIn("release_review", tool.description)
            self.assertIn("rank_review", tool.outputSchema["required"])
            self.assertIn("paired_orders", tool.outputSchema["required"])
            self.assertIn("paired_orders", tool.description)
            self.assertIn("rise_bounds_pct", tool.description)
            self.assertIn("unknown_cash_floor_exact", json.dumps(tool.outputSchema))
            self.assertIn("paired_sales", json.dumps(tool.outputSchema))
            self.assertEqual(expected["paired_orders"]["before"], "2025-09-14")
            self.assertFalse(expected["paired_orders"]["verified_accuracy"])
            self.assertIn("rank_review", tool.description)
            self.assertIn("winner_bounds", json.dumps(tool.outputSchema))
            self.assertEqual(expected["rank_review"]["before"], "2025-09-14")
            self.assertFalse(expected["rank_review"]["verified_accuracy"])
            split = expected["release_review"]
            self.assertEqual(split["before"], "2025-09-14")
            self.assertTrue(split["funded"]["scenarios"])
            self.assertFalse(split["verified_accuracy"] or split["trading_authority"])
            self.assertIn("released", split["profit_review"])
            self.assertEqual(set(tool.outputSchema["$defs"]["ProfitCosts"]["required"]), {"normal", "doubled"})
            self.assertIn("profit_review", tool.description)
            review = expected["profit_review"]
            self.assertEqual(review["horizon_sessions"], 15)
            self.assertFalse(review["automatic_promotion"] or review["verified_accuracy"] or review["trading_authority"])
            self.assertEqual(set(review["costs"]), {"normal", "doubled"})
            for case in review["costs"].values():
                self.assertTrue({"all", "main", "follow_up", "by_signal_year"} <= case["comparison"].keys())
                self.assertIn("training", case)
            self.assertEqual(expected["funded"]["account_dependence"]["controls_verified"], 8)
            self.assertEqual(len(expected["funded"]["scenarios"]), 4)
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            Path(demo["evidence"]).write_text("{}")
            (Path(demo["book"]) / "plan.study.json").write_text("{}")
            response = await client.call_tool("review_reactions", {})
            self.assertEqual(response.structuredContent, reports)
            response = await client.call_tool("replay_horizons", {})
            self.assertEqual(response.structuredContent, expected)
            self.assertFalse(expected["grading_enabled"])
            self.assertEqual(len(expected["swing"]["details"]), 1)
            self.assertGreater(expected["swing"]["details_omitted"], 0)

    async def test_intraday_replay_is_bound_at_start_and_matches_the_saved_cli_report(self):
        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=90))

        folder = Path(self.snapshot[1]).parent
        panel, saved, evidence = (str(folder / name) for name in ("panel.json", "saved.json", "daily.json"))
        await cli("demo", "--market", "uk", "--format", "minute-panel", "--output", panel)
        await cli("demo", "--market", "uk", "--format", "evidence", "--output", evidence)
        options = ["--minute-limit", "1", "--minute-policy", "cost", "--retry-after-receipt"]
        expected = await cli("replay-intraday", "--input", panel, "--output", saved, *options)
        self.assertTrue(expected["retry_after_receipt"])
        args = ["--evidence", evidence, "--as-of", "2025-12-31", "--minute-panel", panel,
                "--minute-record", saved, *options]
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *args])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool = next(t for t in (await client.list_tools()).tools if t.name == "replay_intraday")
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertFalse(tool.annotations.openWorldHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertIn("accounts", tool.outputSchema["required"])
            Path(panel).write_text("{}")
            Path(saved).write_text("{}")
            response = await client.call_tool("replay_intraday", {})
            self.assertFalse(response.isError)
            self.assertEqual(response.structuredContent, expected)

    async def test_forward_is_bound_before_clients_connect(self):
        path = Path(self.snapshot[1]).with_suffix(".snapshot.json")
        earlier = [*self.snapshot]
        earlier[3] = "2025-12-24"
        await asyncio.to_thread(subprocess.check_output, [
            *CLI, "capture", *earlier, "--policy", "economic", "--output", str(path)
        ], timeout=30)
        fixed = [*self.snapshot, "--snapshot", str(path)]
        expected = json.loads(await asyncio.to_thread(
            subprocess.check_output, [*CLI, "evaluate", *fixed], timeout=30))
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *fixed])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            path.write_text("replacement after startup")
            reply = await client.call_tool("evaluate_forward", {})
            self.assertEqual(reply.structuredContent, expected)
            self.assertFalse(expected["verified_forward"])
            self.assertFalse(expected["verified_accuracy"])
            self.assertEqual(expected["status"], "evaluated")
            self.assertIn("decision_coverage", expected)
            self.assertEqual(expected["benchmark_coverage"]["ticker"], "INDEX:NIFTY50")
            for name in ("normal", "doubled"):
                self.assertIn("wilson_95_pct", expected[name]["picks"])
                self.assertIsNotNone(expected[name]["vs_benchmark"])

    async def test_pending_forward_with_precise_document_receipt_preserves_no_grade(self):
        folder = Path(self.snapshot[1]).parent

        async def cli(*args):
            return json.loads(await asyncio.to_thread(subprocess.check_output, [*CLI, *args], timeout=40))

        evidence = folder / "input.evidence.json"
        saved = folder / "original.snapshot.json"
        await cli("demo", "--format", "evidence", "--market", "japan", "--output", str(evidence))
        data = json.loads(evidence.read_bytes())
        session = data["sessions"][-6]
        session.update(calendar_received_at="2025-12-24T08:59:59.999999999+09:00",
                       calendar_known_at="2025-12-24T09:00:00+09:00", calendar_expires_at="2026-01-01T00:00:00Z")
        evidence.write_text(json.dumps(data))
        inputs = ["--evidence", str(evidence), "--selector", "full"]
        await cli("capture", *inputs, "--as-of", session["date"], "--output", str(saved))
        bound = [*inputs, "--snapshot", str(saved), "--as-of", data["sessions"][-2]["date"]]
        expected = await cli("evaluate", *bound)
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *bound])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            spec = next(t for t in (await client.list_tools()).tools if t.name == "evaluate_forward")
            self.assertTrue({"diagnostic_status", "diagnostic_blockers", "verified_accuracy", "capture_timing"}
                            <= set(spec.outputSchema["required"]))
            response = await client.call_tool("evaluate_forward", {})
            self.assertEqual(response.structuredContent, expected)
            self.assertEqual(expected["diagnostic_status"], "pending")
            self.assertEqual(expected["capture_timing"]["captured_utc"], expected["captured_utc"])
            self.assertIsNotNone(expected["capture_timing"]["next_open_utc"])
            self.assertEqual(expected["sessions_needed"], 1)
            self.assertIn("pending_horizon", expected["diagnostic_blockers"])
            self.assertIsNone(expected["normal"])
            self.assertIsNone(expected["doubled"])

    async def test_dated_manifest_tools_preserve_venue_and_policy(self):
        manifest = Path(self.snapshot[1]).with_suffix(".evidence.json")
        await asyncio.to_thread(subprocess.check_output, [
            *CLI, "demo", "--format", "evidence", "--market", "uk", "--output", str(manifest)
        ], timeout=30)
        data = json.loads(manifest.read_bytes())
        del data["cost_bps"]
        data["charges"] = {"version": 1, "buy": [{"name": "commission", "increment": 0.01,
                                                  "bps": 5, "minimum": 1}], "sell": []}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        view = ["--evidence", str(manifest), "--selector", "full", "--as-of", "2025-12-31"]
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *view])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            health = (await client.call_tool("data_health", {})).structuredContent
            self.assertEqual(health["context"]["currency"], "GBP")
            self.assertEqual(health["context"]["charges"], data["charges"])
            self.assertGreater(health["complete_histories"], 0)
            explanation = await client.call_tool("explain_rejection", {"ticker": "XLON:ALPHA"})
            self.assertEqual(explanation.structuredContent["history"]["usable_tail"], 253)
            reply = await client.call_tool("analyze_stock", {"ticker": "XLON:ALPHA"})
            self.assertIsNotNone(reply.structuredContent["facts"]["filing"])
            self.assertTrue((await client.call_tool("backtest_picks", {})).isError)
            compare = (await client.call_tool("compare_strategies", {})).structuredContent
            self.assertEqual(compare["context"], health["context"])
            self.assertEqual(compare["windows"], 39)
            self.assertEqual(compare["doubled"]["charge_multiplier"], 2)
            self.assertFalse(compare["normal"]["top_3"]["opening_proxy"]["receipt_verified"])
            self.assertTrue((await client.call_tool("compare_strategies", {"cost_bps": 10})).isError)

    async def test_session_charges_agree_with_cli_for_both_exit_dates(self):
        from tests.test_evidence import fixture

        market = fixture("XLON", "Europe/London", "GBP", .01, 10)
        del market["cost_bps"]
        market["charges"] = {"version": 2, "buy": [], "sell": [],
                             "session": [{"name": "fixed", "fixed": 1, "increment": .01}]}
        path = Path(self.snapshot[1]).with_suffix(".evidence.json")
        path.write_text(json.dumps(market), encoding="utf8")
        view = ["--evidence", str(path), "--as-of", market["sessions"][-1]["date"]]
        params = StdioServerParameters(command=CLI[0], args=[*CLI[1:], "serve", *view])
        options = {"ticker": "XLON:007.A", "gross_move_pct": .5}
        flags = ["--ticker", "XLON:007.A", "--gross-move-pct", "0.5"]
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            for name in ("paper_plan", "pick_stocks"):
                reply = await client.call_tool(name, options)
                self.assertFalse(reply.isError)
                cli = [*CLI, name.replace("_", "-"), *view, *flags]
                expected = json.loads(await asyncio.to_thread(subprocess.check_output, cli, timeout=30))
                self.assertEqual(reply.structuredContent, expected)
                costs = (expected["cost_sensitivity"] if name == "paper_plan"
                         else expected["matches"][0]["current"]["levels"]["scenarios"]["custom"])
                self.assertEqual(costs["normal"]["sell_charges"]["total"], 1)
                self.assertEqual(costs["same_session"]["normal"]["sell_charges"]["total"], 0)
