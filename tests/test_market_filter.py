"""Original annual estimates, two separate clocks and independent funded accounts."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.market_filter import FilterHistory, current_conditions
from stock_pick_lab.order_dashboard import _market_panel
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


def panel():
    data = fixture(count=275)
    data["market_index"] = "INDEX:SECTOR"
    second = [dict(row, ticker="INDEX:SECTOR", issuer="SECTOR") for row in data["bars"][1::2]]
    data["bars"].extend(second)
    return data, second


def study(view, batches, *, detail=10, enabled=True, costs=("normal", "doubled"), **kwargs):
    terms = {key: _terms(view, None, 100000, i) for i, key in enumerate(costs, 1)}
    return compare_accounts(view, tuple(batches), {"swing": batches}, {"swing": 15}, terms, 100000,
                            FundingOptions(**kwargs), detail, set(), order_review=True, market_filter=enabled)


def cli(*args):
    return run(parser().parse_args(list(args)))


class MarketReplayTests(unittest.TestCase):
    def test_repeated_reversed_and_out_of_range_signals_are_invalid(self):
        view = market(panel()[0])
        terms = {key: _terms(view, None, 100000, i) for i, key in enumerate(("normal", "doubled"), 1)}
        batches = {i: [offer(view, i)] for i in (254, 258)}
        for schedule in ((254, 254, 258), (258, 254), (False, 258), (254, 275), (-1,)):
            with self.subTest(schedule=schedule), self.assertRaisesRegex(ValueError, "market schedule"):
                compare_accounts(view, schedule, {"swing": batches}, {"swing": 15}, terms, 100000,
                                 FundingOptions(), 10, set(), market_filter=True)

    def test_a_returned_observation_cannot_rewrite_the_previous_close(self):
        view = market(panel()[0])
        history = FilterHistory(3)
        prior = history.record(view.at(254).market())
        prior["same_market"]["reasons"].append("bad")
        prior["same_market"]["status"] = "refused"
        following = view.at(255).market()
        self.assertEqual(history.record(following)["prior_market"], current_conditions(following)["prior_market"])
        self.assertEqual(history.report()["details"][0]["same_market"]["status"], "allowed")
        later = view.at(259).market()
        self.assertEqual(history.record(later)["prior_market"], current_conditions(later)["prior_market"])

    def test_prior_and_current_closes_gate_only_new_proposals(self):
        data, second = panel()
        second[254].update(open=116, high=116.2, low=115, close=116)
        view = market(data)
        # A price shock arrives on signal 254, after the previous session closed.
        batches = {i: [offer(view, i)] for i in (254, 255)}
        frozen = deepcopy(batches)
        base = compare(view, batches)
        reviewed = study(view, batches)
        self.assertEqual(frozen, batches)
        self.assertEqual(reviewed["market_filter"]["observations"], 2)
        self.assertNotEqual(reviewed["comparison_id"], base["comparison_id"])
        hidden = study(view, batches, detail=0)
        self.assertEqual(reviewed["comparison_id"], hidden["comparison_id"])
        self.assertFalse(hidden["market_filter"]["details"])
        for case, control in zip(reviewed["scenarios"], base["scenarios"], strict=True):
            for field in ("original", "confirmed", "difference"):
                self.assertEqual(case[field], control[field])
            self.assertEqual(case["prior_market"]["sales"], control["original"]["sales"])
            self.assertEqual(case["prior_market"]["sales"]["completed"], 1)
            self.assertEqual(case["same_market"]["sales"]["completed"], 0)
            self.assertEqual(case["market_checks"]["prior_market"]["allowed"], 1)
            self.assertEqual(case["market_checks"]["same_market"]["refused"], 2)
            self.assertEqual(case["prior_market"]["reasons"], {"market_refused": 1})
            attribution = case["market_checks"]["same_market"]["attribution"]
            self.assertTrue(attribution["reconciled"])
            self.assertEqual(attribution["refused"]["completed"], 1)
            self.assertIsNone(case["same_market_vs_original"]["checks"]["positive_net"])
            self.assertTrue(case["order_review"]["prior_market"]["reconciled"])
            self.assertIn("Cash change vs original", _market_panel(case, "same_market", "USD"))
            case["market_checks"]["same_market"]["allowed"] = 1
            with self.assertRaisesRegex(ValueError, "proposal counts"):
                _market_panel(case, "same_market", "USD")

    def test_missing_close_never_uses_an_older_bar_or_a_later_correction(self):
        data, second = panel()
        second[253]["received_at"] = data["sessions"][254]["open"]
        view = market(data)
        batches = {254: [offer(view, 254)], 255: [offer(view, 255, original="below_half")]}
        result = study(view, batches)
        record = result["market_filter"]["details"][0]
        self.assertEqual(record["prior_market"]["status"], "unavailable")
        self.assertEqual(record["same_market"]["status"], "allowed")
        self.assertEqual(record["prior_market"]["as_of"], data["sessions"][253]["date"])
        for case in result["scenarios"]:
            self.assertEqual(case["prior_market"]["reasons"], {"market_unavailable": 1, "original_rejection": 1})
            self.assertEqual(case["same_market"]["sales"], case["original"]["sales"])
            self.assertEqual(case["market_checks"]["prior_market"]["unavailable"], 1)
            self.assertEqual(case["market_checks"]["prior_market"]["attribution"]["unavailable"]["completed"], 1)
        second[253].update(close=117, low=116)
        changed = study(market(data), batches)["market_filter"]["details"][0]
        self.assertEqual(changed["prior_market"], record["prior_market"])
        self.assertNotEqual(changed["same_market"]["digest"], record["same_market"]["digest"])

    def test_legacy_index_absence_never_approves_a_purchase(self):
        view = market(fixture(count=275))
        rows = {254: [offer(view, 254)]}
        result = study(view, rows)
        for case in result["scenarios"]:
            self.assertEqual(case["original"]["sales"]["completed"], 1)
            for timing in ("same_market", "prior_market"):
                self.assertEqual(case[timing]["reasons"], {"market_unavailable": 1})
                self.assertEqual(case["market_checks"][timing]["unavailable"], 1)
                self.assertFalse(case[timing]["reserved"])
        self.assertFalse(result["automatic_promotion"])

    def test_open_positions_and_later_price_gaps_withhold_attribution(self):
        data, _ = panel()
        view = market(data, 257)
        batch = {254: [offer(view, 254)]}
        report = study(view, batch)
        for case in report["scenarios"]:
            self.assertFalse(case["prior_market"]["complete"])
            self.assertIsNone(case["prior_market_vs_original"])
            self.assertIsNone(case["market_checks"]["prior_market"]["attribution"])
            self.assertIn("until both accounts settle", _market_panel(case, "prior_market", "USD"))
        data["bars"][2 * 260]["received_at"] = data["sessions"][261]["open"]
        stopped = study(market(data), batch)
        for case in stopped["scenarios"]:
            self.assertTrue(case["prior_market"]["halt"])
            self.assertIsNone(case["market_checks"]["prior_market"]["attribution"])

    def test_later_signals_remain_visible_when_an_earlier_account_halts(self):
        data, _ = panel()
        data["bars"][2 * 257]["received_at"] = data["sessions"][259]["open"]
        view = market(data)
        result = study(view, {i: [offer(view, i)] for i in (254, 259)})
        for case in result["scenarios"]:
            self.assertEqual(case["original"]["considered"], 1)
            self.assertIn("2 scheduled proposals", _market_panel(case, "prior_market", "USD"))

    def test_reject_ambiguous_offers_and_unpaired_costs(self):
        view = market(fixture(count=275))
        item = offer(view, 254)
        for field, bad in (("rank", True), ("rank", 4), ("original", "active"), ("score", None)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                study(view, {254: [dict(item, **{field: bad})]})
        with self.assertRaises(ValueError):
            study(view, {254: [item, dict(item, rank=2)]})
        with self.assertRaises(ValueError):
            study(view, {254: [item]}, enabled=1)
        with self.assertRaises(ValueError):
            study(view, {254: [item]}, costs=("normal",))

    def test_demo_end_to_end_and_dashboard(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            demo = cli("demo", "--market", "us", "--format", "market-replay", "--output", str(folder / "demo"))
            args = ("--evidence", demo["evidence"], "--selector", "full", "--as-of", demo["as_of"])
            book = (*args, "--book", demo["book"], "--study-id", demo["study_id"])
            plain = cli("pick-stocks", *args)
            analysis = cli("pick-stocks", *args, "--market-context")
            context = analysis.pop("market_conditions")
            self.assertEqual(plain, analysis)
            self.assertEqual(context, cli("overview", *args, "--market-context")["market_conditions"])
            self.assertEqual(context["same_market"]["as_of"], demo["as_of"])
            self.assertNotEqual(context["prior_market"]["as_of"], demo["as_of"])
            with self.assertRaisesRegex(ValueError, "funded-horizons"):
                cli("replay-horizons", *book, "--market-filter")
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                cli("serve", *book, "--market-filter", "--funded-horizons")
            output = folder / "market.html"
            params = ("replay-horizons", *book, "--funded-horizons", "--market-filter", "--recency")
            report = cli(*params, "--order-dashboard", str(output))
            self.assertIn("market_review", report)
            self.assertFalse(report["verified_accuracy"])
            self.assertEqual(report["market_review"]["prior_market"]["swing"]["status"], "insufficient_evidence")
            self.assertIn("Previous session", output.read_text(encoding="utf-8"))
            self.assertIn("Same close", output.read_text(encoding="utf-8"))
            self.assertIn("Market conditions", output.read_text(encoding="utf-8"))
            self.assertEqual(report["funded"]["market_filter"]["observations"], demo["windows"])
            self.assertEqual(len(report["funded"]["scenarios"]), 4)
            json.dumps(report, allow_nan=False)
