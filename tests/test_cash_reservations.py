"""Synthetic, paired horizon choices with an unchanged decision calendar."""

import asyncio
import json
import sys
import unittest
from copy import deepcopy
from decimal import Decimal as D
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.cash_reservations import (
    Offer,
    _feedback,
    _policies,
    capture,
    checked_reservations,
    compare_reservations,
)
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions
from stock_pick_lab.paired_replay import _plans
from tests import test_horizon_replay
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def choices(score, name="swing"):
    return Offer(name, {}, (2, 3), (D(score), D(score)))


class DecisionTests(unittest.TestCase):
    def test_order_size_and_forecast_are_captured_without_the_settlement(self):
        decision = {"status": "ranked", "leaders": {
            "direct": {"ticker": "XLON:A", "positive": False},
            "participation": {"ticker": "XLON:B", "positive": True}}}
        estimates = {"normal": {"participation": D("2.5")}, "doubled": {"participation": D("1.2")}}
        row = {"ticker": "XLON:B", "screen_rank": 8}
        sizes = {"normal": {"quantity": 10}, "doubled": {"quantity": 9}}
        result = capture("swing", "participation", decision, [(row, None, sizes, {}, {}, estimates, None)])
        sizes["normal"]["quantity"] = 7
        estimates["normal"]["participation"] = D(-1)
        self.assertEqual(set(result), {"challenger"})
        self.assertEqual(result["challenger"].quantities, (10, 9))
        self.assertEqual(result["challenger"].forecasts, (D("2.5"), D("1.2")))
        self.assertEqual(result["challenger"].row["screen_rank"], 8)
        self.assertNotIn("rank", row)

    def test_feedback_uses_worse_cost_after_peak_loss_including_first_decline(self):
        self.assertEqual(_feedback([(4, 2)] * 89), (None, None))
        self.assertEqual(_feedback([(4, -3), (1, 5)] + [(0, 0)] * 88), (2, -1))
        self.assertEqual(_feedback([(4, 9), (-2, -1)] + [(0, 0)] * 88), (2, 0))
        self.assertEqual(_feedback([(0, 0)] * 89 + [None]), (None, None))

    def test_horizon_choice_uses_lower_exact_fee_forecast_and_never_substitutes_for_veto(self):
        a = choices(3)
        b = Offer("positional", {}, (2, 2), (D(1), D(99)))
        offers = {"swing": {"direct": a, "challenger": a}, "positional": {"direct": b, "challenger": b}}
        scores = {"swing": (5, -2), "positional": (3, 1)}
        policy = _policies(offers, scores)
        self.assertIs(policy["largest"], a)
        self.assertIsNone(policy["veto"])
        self.assertIs(policy["switch"], b)
        self.assertIs(policy["return_switch"], a)
        b = choices("18.00000000000000000000000000001", "positional")
        offers["positional"]["challenger"] = b
        self.assertIs(_policies(offers, scores)["per_session"], b)
        offers["positional"]["challenger"] = choices(18, "positional")
        self.assertIs(_policies(offers, scores)["per_session"], a)
        scores["positional"] = (None, None)
        self.assertIsNone(_policies(offers, scores)["switch"])

    def test_fractional_changes_preserve_subcent_ties(self):
        delta = Fraction(1, 10**39)
        self.assertEqual(_feedback([(delta, delta * 2)] + [(0, 0)] * 89), (delta, delta))


class SharedReservationsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = market(fixture(count=439))
        cls.days = tuple(cls.view.evidence._source.calendar)
        cls.terms = {k: _terms(cls.view, None, 100000, j)
                     for j, k in enumerate(("normal", "doubled"), 1)}

    def proposals(self, index):
        row = dict(offer(self.view, index), cash="kept")
        row.pop("expected_gross")
        view = self.view.at(index).market(selector="full")
        plans = _plans(view, [row], self.terms, 100000)
        qty = tuple(plans[k][row["ticker"]]["quantity"] for k in ("normal", "doubled"))
        self.assertTrue(all(qty))
        forecasts = {}
        for horizon, score in (("swing", 4), ("positional", 7)):
            leader = Offer(horizon, row, qty, (D(score + 1), D(score)))
            forecasts[horizon] = {"direct": leader, "challenger": leader}
        return forecasts

    def run_book(self, schedule, *, limit=5, view=None, split=344, funding=None):
        return compare_reservations(view or self.view, self.days, schedule, self.terms, 100000,
                                    self.days[split], "two_stage", "ab" * 32, limit, funding=funding)

    def test_a_missing_mark_halts_only_exposed_accounts_and_keeps_the_index(self):
        raw = fixture(count=439)
        raw["bars"][2 * 344]["received_at"] = raw["sessions"][345]["open"]
        row = self.run_book({252: {}, 342: self.proposals(342)}, view=market(raw))["windows"]["continuous"]
        for key in ("normal", "doubled"):
            cost = row["costs"][key]
            self.assertIsNotNone(cost["benchmark_return_pct"])
            accounts = cost["accounts"]
            self.assertEqual(accounts["largest"]["unresolved"], 1)
            self.assertIsNone(accounts["largest"]["return_pct"])
            self.assertEqual(accounts["switch"]["return_pct"], 0.)
            self.assertIsNone(accounts["switch"]["edge_vs_largest_pp"])

    def test_issuer_notice_blocks_a_reservation_without_changing_the_frozen_choice(self):
        raw = fixture(count=439)
        proposals = self.proposals(342)
        row = proposals["positional"]["direct"].row
        # The first eligible review close is after the publication session.
        clock = raw["sessions"][341]["open"]
        notice = {"id": "N", "ticker": row["ticker"], "issuer": row["issuer"], "published_at": clock,
                  "received_at": clock, "through": str(self.days[350])}
        header = {key: raw[key] for key in ("exchange", "source_id", "calendar_id")}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            path.write_text(json.dumps(dict(header, format=1, notices=[notice])), encoding="utf-8")
            report = self.run_book({252: {}, 342: proposals}, funding=FundingOptions(notices=path))
            delayed = self.run_book({252: {}, 342: proposals},
                                    funding=FundingOptions(notices=path, review="second_close"))
        self.assertEqual((report["notice_mode"], report["notice_count"]), ("first_close", 1))
        account = report["windows"]["continuous"]["costs"]["normal"]["accounts"]["largest"]
        self.assertEqual(account["chosen"]["positional"], 1)
        self.assertEqual(account["reasons"], {"issuer_notice": 1})
        self.assertEqual(account["reserved"], 0)
        other = delayed["windows"]["continuous"]["costs"]["normal"]["accounts"]["largest"]
        self.assertEqual(other["chosen"], account["chosen"])
        self.assertEqual(other["reserved"], 1)
        self.assertNotEqual(report["comparison_id"], delayed["comparison_id"])

    def test_competing_offers_share_cash_and_do_not_replace_blocked_reservations(self):
        schedule = {252: {}, 342: self.proposals(342), 343: self.proposals(343), 344: self.proposals(344)}
        report = self.run_book(schedule)
        windows = report["windows"]
        whole = windows["continuous"]
        self.assertEqual((whole["warmup_dates"], whole["comparison_dates"], whole["competing_dates"]), (1, 3, 3))
        self.assertEqual(windows["paused"]["withheld_dates"], 2)
        self.assertEqual(windows["restart"]["scheduled_dates"], 1)
        for group in ("costs", "adverse_costs"):
            for key in ("normal", "doubled"):
                accounts = whole[group][key]["accounts"]
                selected = accounts["largest"]
                self.assertTrue(selected["complete"])
                self.assertEqual(selected["chosen"], {"swing": 0, "positional": 3})
                self.assertEqual(selected["ledger_id"], accounts["positional"]["ledger_id"])
                self.assertEqual(accounts["swing"]["ledger_id"], accounts["per_session"]["ledger_id"])
                self.assertEqual(selected["considered"], 3)
                self.assertGreater(selected["reserved"], 0)
                self.assertLess(selected["reserved"], selected["considered"])
                self.assertEqual(selected["edge_vs_largest_pp"], 0.)
                self.assertEqual(accounts["veto"]["reserved"], 0)
                self.assertEqual(accounts["switch"]["reserved"], 0)
                self.assertEqual(accounts["veto"]["return_pct"], 0.)
                self.assertIsNotNone(selected["max_drawdown_pct"])
                self.assertIsNotNone(whole[group][key]["benchmark_return_pct"])
        self.assertEqual(whole["last_decisions"][1]["through"], str(self.days[341]))
        self.assertEqual(whole["last_decisions"][1]["quality"]["swing"]["protected"], 0.)
        self.assertEqual(whole["last_decisions"][2]["quality"]["swing"]["protected"], 0.)
        self.assertNotEqual(whole["last_decisions"][3]["quality"]["swing"]["protected"], 0.)
        self.assertEqual(windows["restart"]["last_decisions"][0], whole["last_decisions"][3])
        self.assertEqual(windows["paused"]["last_decisions"][-1], whole["last_decisions"][3])
        self.assertTrue(report["synthetic"])
        self.assertEqual(report["context"]["exchange"], "XNAS")
        self.assertFalse(report["verified_accuracy"] or report["automatic_promotion"] or report["trading_authority"])
        hidden = self.run_book(schedule, limit=0)
        self.assertEqual(hidden["comparison_id"], report["comparison_id"])
        self.assertEqual(hidden["windows"]["continuous"]["last_decisions"], [])
        self.assertEqual(hidden["windows"]["continuous"]["costs"], whole["costs"])
        json.dumps(report, allow_nan=False)

    def test_missing_date_breaks_continuity_while_skipped_dates_do_not_break_the_pause(self):
        report = self.run_book({252: {}, 342: None, 344: self.proposals(344)})
        for name in ("continuous", "paused", "restart"):
            row = report["windows"][name]
            lost = name == "continuous"
            self.assertEqual(row["missing_dates"], int(lost))
            result = row["costs"]["normal"]["accounts"]["largest"]
            self.assertEqual(result["complete"], not lost)
            self.assertEqual(result["return_pct"] is None, lost)
            self.assertEqual(result["edge_vs_largest_pp"] is None, lost)
        self.assertIsNone(report["windows"]["restart"]["last_decisions"][0]["quality"]["swing"]["protected"])

    def test_a_short_calendar_and_unreleased_tail_cannot_be_reported_as_cash_returns(self):
        signals = {252: {}, 342: self.proposals(342)}
        report = self.run_book(signals, view=market(fixture(count=439), cutoff=343))
        result = report["windows"]["continuous"]["costs"]["doubled"]["accounts"]["largest"]
        self.assertFalse(result["complete"])
        self.assertIsNone(result["max_drawdown_pct"])
        self.assertIsNone(result["return_pct"])
        self.assertEqual(report["windows"]["restart"]["scheduled_dates"], 0)
        clipped = self.run_book({252: {}, 350: self.proposals(350)})
        self.assertIsNone(clipped["windows"]["continuous"]["due"])
        self.assertEqual(clipped["windows"]["continuous"]["comparison_dates"], 0)

    def test_lower_available_lot_fails_instead_of_reusing_the_higher_forecast(self):
        data = self.proposals(342)
        choice = data["positional"]["challenger"]
        data["positional"]["challenger"] = choice._replace(quantities=tuple(n + 1 for n in choice.quantities))
        row = self.run_book({252: {}, 342: data})["windows"]["continuous"]
        for cost in ("normal", "doubled"):
            account = row["costs"][cost]["accounts"]["largest"]
            self.assertEqual(account["reserved"], 0)
            self.assertEqual(account["reasons"], {"forecast_quantity_changed": 1})


class ReservationInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.create("slot-replay")
        self.options = ["--two-stage-cash", "--cash-from", self.case.demo["first_signal"],
                        "--release-before", "2025-12-25", "--cash-reservations", "--detail-limit", "0"]

    def test_cli_validation_and_consistent_empty_review(self):
        with self.assertRaisesRegex(ValueError, "two-stage-cash"):
            self.case.replay("--cash-reservations")
        with self.assertRaisesRegex(ValueError, "cash-reservations"):
            self.case.replay("--reservation-summary")
        full = self.case.replay(*self.options)
        data = self.case.replay(*self.options, "--reservation-summary")
        self.assertEqual(data, checked_reservations(full))
        self.assertEqual(data["cash_review_id"], full["two_stage_cash"]["review_id"])
        self.assertEqual(data["context"], full["context"])
        self.assertEqual(data["study_id"], full["study_id"])
        self.assertEqual(data, checked_reservations(json.loads(json.dumps(full, sort_keys=True))))
        for row in data["windows"].values():
            self.assertEqual(row["comparison_dates"], 0)
            for account in row["costs"]["normal"]["accounts"].values():
                self.assertFalse(account["complete"])
                self.assertIsNone(account["return_pct"])
        altered = deepcopy(full)
        altered["cash_reservations"]["windows"]["continuous"]["competing_dates"] += 1
        with self.assertRaises(ValueError):
            checked_reservations(altered)

    @unittest.skipUnless(find_spec("mcp"), "Install mcp")
    def test_mcp_uses_the_same_fixed_review_without_arguments(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        c = self.case
        expected = c.replay(*self.options, "--reservation-summary")
        server = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "stock_pick_lab", "serve", "--horizon-replay", *c.inputs,
            "--as-of", c.demo["as_of"], *self.options])

        async def check():
            async with stdio_client(server) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool = next(t for t in (await client.list_tools()).tools if t.name == "review_cash_reservations")
                self.assertEqual(tool.inputSchema["properties"], {})
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertFalse(tool.annotations.openWorldHint)
                self.assertIn("comparison_dates", json.dumps(tool.outputSchema))
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)

        asyncio.run(check())
