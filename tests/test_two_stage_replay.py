"""Exercise the public two-stage comparison with frozen fictional orders."""

import asyncio
import json
import sys
import unittest
from datetime import date, timedelta
from importlib.util import find_spec
from unittest.mock import patch

from stock_pick_lab.cash_fit import CashFit
from stock_pick_lab.cash_replay import _bought, _settle, cash_summary, freeze
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_replay import replay_horizons
from tests import test_horizon_replay
from tests.test_two_stage_fit import COUNT, START, feed, rows


class TwoStageReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = c = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(c.doCleanups)
        c.setUp()
        c.create("slot-replay")
        cls.args = ("--two-stage-cash", "--cash-from", c.demo["first_signal"], "--release-before", "2025-12-25")

    def test_fail_before_file_access_for_mixed_or_incomplete_options(self):
        c = self.case
        with patch("stock_pick_lab.__main__.load_evidence", side_effect=AssertionError("unexpected evidence")):
            for args, reason in (
                (self.args[:1], "cash-from"),
                (self.args[:3], "release-before"),
                ((*self.args, "--participation-pin", "1" * 64), "participation"),
                ((*self.args, "--participation-panel", "unsupported.json"), "participation"),
                ((*self.args[:3], "--release-before", self.args[2]), "cash-from"),
            ):
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, reason):
                    c.replay(*args)
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                c.invoke("serve", *c.inputs, "--as-of", c.demo["as_of"], *self.args)
        market = load_evidence(c.evidence, date.fromisoformat(c.demo["as_of"])).market(selector="full")
        book = load_forecast_history(market, c.book, c.demo["study_id"])
        with self.assertRaisesRegex(ValueError, "two-stage"):
            replay_horizons(market, book, two_stage_cash=1)

    def test_purged_periods_separate_signal_only_and_reuse_opening_labels(self):
        c = self.case
        ordinary = c.replay(*self.args[3:])
        with patch("stock_pick_lab.cash_replay._bought", wraps=_bought) as bought:
            replay = c.replay(*self.args)
        for field in ("swing", "positional", "release_review", "reservation_set_id"):
            self.assertEqual(replay[field], ordinary[field])
        self.assertNotEqual(replay["evidence_id"], ordinary["evidence_id"])
        self.assertNotIn("participation_cash", replay)
        cash = replay["two_stage_cash"]
        self.assertEqual(cash["method"], "two-stage-cash-v1")
        self.assertEqual(bought.call_count, sum(order[cost]["quantity"] > 0
                         for d in cash["swing"]["details"] for order in d["orders"] for cost in ("normal", "doubled")))
        self.assertGreater(bought.call_count, 0)
        for key, released in (("swing", 6), ("positional", 1)):
            section = cash[key]
            self.assertEqual(section["released"]["scheduled_dates"], released)
            self.assertEqual(section["withheld_dates"], 6 - released)
            self.assertEqual(section["signal_only"]["scheduled_dates"], 6)
            self.assertEqual(section["signal_only"]["states"], {"mature": 6})
            self.assertNotIn("passed", section["signal_only"]["normal"])
            self.assertIsNone(section["signal_only"]["normal"]["date_rmse"]["two_stage"])
            self.assertEqual(section["status"], "insufficient_evidence")
        self.assertEqual(cash["swing"]["details"][-1]["support"]["normal"]["purchases"],
                         cash["positional"]["details"][-1]["support"]["normal"]["purchases"])
        self.assertTrue(all(o["normal"]["components"] is None for o in cash["swing"]["details"][0]["orders"]))
        summary = cash_summary(replay)
        self.assertEqual(len(summary["cases"]), 8)
        for horizon in ("swing", "positional"):
            for period in ("released", "later"):
                window = cash[horizon][period]
                ranking = summary[horizon]["ordering"][period]
                self.assertEqual(ranking, window["ordering"])
                self.assertEqual(ranking["unscored_dates"], window["scheduled_dates"])
                self.assertIsNone(ranking["two_stage"]["within_date_auc"])
            self.assertNotIn("ordering", cash[horizon]["signal_only"])
        self.assertTrue(summary["synthetic"])
        self.assertNotIn("panel_digest", summary)
        self.assertNotIn("panel_dates", summary)
        for row in summary["cases"]:
            self.assertIn("two_stage", row["observed_sales"])
            self.assertIn("shared", row["changes"])
            self.assertIn("mse_change", row)
            self.assertIsNone(row["passed"])
        self.assertEqual(summary, c.replay(*self.args, "--cash-summary", "--detail-limit", "0"))
        other = c.replay(*self.args[:-1], "2025-12-26")["two_stage_cash"]
        self.assertNotEqual(cash["review_id"], other["review_id"])
        self.assertEqual(cash["control_id"], other["control_id"])
        json.dumps(replay, allow_nan=False)

    def test_preceding_fictional_history_produces_scored_orders_at_both_costs(self):
        def fitted(challenger, *, opening_from):
            fit = CashFit(challenger, opening_from=opening_from)
            if opening_from is not None:
                for i in range(COUNT):
                    day = START + timedelta(days=i * 10)
                    for owner in (opening_from, fit):
                        feed(owner, day, rows())
            return fit

        pending, expected = [], {}

        def choose(day, challenger, proposals):
            proposals = list(proposals)
            pending.append(day)
            ranking = {}
            for model in ("direct", challenger):
                scores = {ticker: min(a[model], b[model]) for ticker, _, n, d, a, b in proposals if n and d}
                best = max(scores.values())
                tied = sorted(t for t, value in scores.items() if value == best)
                ranking[model] = float(best), tied[0], len(tied)
            result = freeze(day, challenger, proposals)
            expected[result["selection_id"]] = ranking
            return result

        def settle(projections, first, terminal, day, *args):
            self.assertEqual(pending, [day])
            pending.clear()
            return _settle(projections, first, terminal, day, *args)

        with (patch("stock_pick_lab.cash_replay.CashFit", fitted),
              patch("stock_pick_lab.cash_replay.freeze", choose),
              patch("stock_pick_lab.cash_replay._settle", settle)):
            cash = self.case.replay(*self.args)["two_stage_cash"]
        self.assertFalse(pending)
        for name in ("swing", "positional"):
            section = cash[name]
            ranking = section["released"]["ordering"]
            self.assertGreater(ranking["orders"], 3 * ranking["scored_dates"])
            self.assertEqual(ranking["scored_dates"], section["released"]["scheduled_dates"])
            frozen = section["details"][0]["first_choices"]
            self.assertEqual(frozen["status"], "ranked")
            candidates = sorted(o["ticker"] for o in section["details"][0]["orders"]
                                if o["normal"]["quantity"] and o["doubled"]["quantity"])
            self.assertEqual(frozen["eligible"], len(candidates))
            for model in ("direct", "two_stage"):
                leader = frozen["leaders"][model]
                self.assertEqual((leader["floor"], leader["ticker"], leader["ties"]),
                                 expected[frozen["selection_id"]][model])
                scored = ranking["first_choices"]["by_model"][model]["normal"]["all"]["dates"]
                self.assertEqual(scored, ranking["scored_dates"])
            for cost in ("normal", "doubled"):
                orders = section["details"][0]["orders"]
                self.assertIsNone(orders[0][cost]["components"])
                first = next(order[cost] for order in orders if order[cost]["quantity"])
                self.assertEqual(first["components"], {"purchase_probability": .5, "net_if_purchased": 3.0})
                self.assertEqual(first["forecasts"]["two_stage"], 1.5)
                self.assertEqual(first["forecasts"]["direct"], 2.25)
                scored = section["released"][cost]["top_3"]["scored"]
                self.assertEqual(scored, 9 if name == "swing" else 2)
                self.assertEqual(section["signal_only"][cost]["scored"], 9)
            self.assertEqual(section["status"], "failed" if name == "swing" else "insufficient_evidence")

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to test the agent connection")
    def test_only_startup_options_can_select_the_comparison(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        c = self.case
        expected = c.replay(*self.args)
        server = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "stock_pick_lab", "serve", "--horizon-replay", *c.inputs,
            "--as-of", c.demo["as_of"], *self.args,
        ])

        async def check():
            async with stdio_client(server) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tools = {t.name: t for t in (await client.list_tools()).tools}
                self.assertIn("two_stage_cash", tools["replay_horizons"].outputSchema["required"])
                for name, value in (("review_cash_forecasts", cash_summary(expected)), ("replay_horizons", expected)):
                    self.assertTrue(tools[name].annotations.readOnlyHint)
                    self.assertFalse(tools[name].annotations.openWorldHint)
                    self.assertEqual(tools[name].inputSchema["properties"], {})
                    self.assertNotIn("panel_digest", json.dumps(tools[name].outputSchema))
                    response = await client.call_tool(name, {})
                    self.assertFalse(response.isError)
                    self.assertEqual(response.structuredContent, value)

        asyncio.run(check())
