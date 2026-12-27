"""Omission replays retain the decision clock, original ranks and full exit window."""

import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_spacing_funding import vote


def compare(view, rows, *, schedule=None, study=True, detail=20, **options):
    terms = {k: _terms(view, None, 100000, i) for i, k in enumerate(("normal", "doubled"), 1)}
    return compare_accounts(view, tuple(rows) if schedule is None else schedule, {"swing": rows},
                            {"swing": 15}, terms, 100000, FundingOptions(**options), detail, set(),
                            training_spacing=True, account_dependence=study)


def _group(report):
    audit = report["account_dependence"]
    assert audit["status"] == "complete"
    group, = audit["groups"]
    return group


class DependenceTests(unittest.TestCase):
    def test_replays_include_the_stock_that_claimed_a_slot_but_never_filled(self):
        data = fixture(count=268)
        first = vote(market(data), 252, refit=True, spaced=True)
        other = {"ticker": "XNAS:OTHER", "issuer": "HILL"}
        data["listings"].append({**data["listings"][0], **other})
        data["bars"].extend([{**bar, **other} for bar in data["bars"] if bar["issuer"] == "CITY"])
        # A fee veto still uses a correlation slot in the rank account.
        rows = {252: [dict(first, expected_gross=.000001), {**first, **other, "rank": 2}]}
        view = market(data)
        result = compare(view, rows)
        group = _group(result)
        self.assertEqual(group["overlap"]["scenarios"], 4)
        for cost in ("normal", "doubled"):
            case = group[cost]
            self.assertEqual(case["issuers"]["cases"], 2)
            self.assertEqual(case["control_net"], "0")
            self.assertEqual(case["quarters"]["cases"], 1)
            by_key = {r["omitted"]: r for r in case["issuers"]["details"]}
            surprise = by_key["CITY"]
            self.assertEqual(surprise["removed"], 0)
            self.assertEqual(surprise["additional"], 1)
            self.assertEqual(surprise["subtraction_net"], "0")
            self.assertGreater(Decimal(surprise["replay_net"]), 0)
            self.assertEqual(surprise["other_net_change"], surprise["replay_net"])
            self.assertEqual(by_key["HILL"]["completed"], 0)
        self.assertFalse(result["verified_accuracy"])
        json.dumps(result, allow_nan=False)

    def test_interruption_identifies_both_the_omission_and_the_newly_blocked_position(self):
        data = fixture(count=268)
        first = vote(market(data), 252, refit=True, spaced=True)
        other = {"ticker": "XNAS:OTHER", "issuer": "HILL"}
        data["listings"].append({**data["listings"][0], **other})
        missing = data["sessions"][254]["date"]
        data["bars"].extend([{**bar, **other} for bar in data["bars"]
                             if bar["issuer"] == "CITY" and bar["date"] != missing])
        rows = {252: [dict(first, expected_gross=.000001), {**first, **other, "rank": 2}]}
        audit = compare(market(data), rows, detail=0)["account_dependence"]
        self.assertEqual(audit["blocked_by"], ["incomplete_omission"])
        failure = audit["interrupted"]
        self.assertEqual(failure["halt"]["ticker"], other["ticker"])
        self.assertEqual((failure["kind"], failure["omitted"]), ("issuer", "CITY"))
        for group in audit["groups"]:
            self.assertIsNone(group["normal"])
            self.assertIsNone(group["doubled"])

    def test_prior_position_survives_an_omitted_signal_quarter_including_the_open(self):
        view = market(fixture(count=309))
        i = view.sessions.index(date(2025, 12, 31))
        rows = {n: [vote(view, n, refit=True, spaced=True)] for n in (i, i + 1)}
        report = compare(view, rows)
        group = _group(report)
        for cost in ("normal", "doubled"):
            case = group[cost]
            earlier, later = case["quarters"]["details"]
            self.assertEqual((earlier["omitted"], later["omitted"]), ("2025-Q4", "2026-Q1"))
            self.assertEqual((later["unchanged"], later["removed"]), (1, 0))
            self.assertEqual(later["replay_net"], case["control_net"])
            self.assertEqual((earlier["removed"], earlier["additional"]), (1, 1))
            self.assertEqual(case["issuers"]["details"][0]["replay_net"], "0")
        self.assertEqual(group["overlap"]["completed"]["distinct_signal_issuer"], 1)

    def test_detail_limit_is_display_only_and_older_accounts_keep_their_results(self):
        view = market(fixture(count=270))
        rows = {252: [vote(view, 252, refit=True)]}
        prior = compare(view, rows, study=False)
        original = deepcopy(rows)
        report = compare(view, rows)
        hidden = compare(view, rows, detail=0)
        self.assertEqual(rows, original)
        self.assertNotIn("account_dependence", prior)
        self.assertEqual(prior["scenarios"], report["scenarios"])
        self.assertNotEqual(prior["comparison_id"], report["comparison_id"])
        self.assertEqual(report["comparison_id"], hidden["comparison_id"])
        self.assertEqual(_group(hidden)["normal"]["issuers"]["details"], [])
        self.assertEqual(_group(hidden)["normal"]["issuers"]["details_omitted"], 1)
        self.assertEqual(report["account_dependence"]["controls_verified"], 4)
        self.assertEqual(report["account_dependence"]["omission_accounts"], 4)

    def test_missing_record_or_unsettled_window_never_supplies_a_range(self):
        full = market(fixture(count=270))
        row = vote(full, 252, refit=True)
        for view, dates in ((full, (252, 253)), (market(fixture(count=259)), (252,))):
            audit = compare(view, {252: [row]}, schedule=dates)["account_dependence"]
            self.assertEqual(audit["status"], "incomplete")
            self.assertIn("incomplete_control", audit["blocked_by"])
            self.assertEqual(audit["omission_accounts"], 0)
            self.assertIsNone(audit["groups"][0]["normal"])
            self.assertIsNone(audit["groups"][0]["overlap"]["opportunity_ceiling"])

    def test_unknown_costs_cannot_supply_zero_returns_or_a_completed_sample(self):
        data = fixture(count=268)
        del data["cost_bps"]
        view = market(data)
        report = compare(view, {252: [vote(view, 252, refit=True, spaced=True)]})
        for case in report["scenarios"]:
            self.assertFalse(case["complete"])
            self.assertIsNone(case["benchmark_return_pct"])
            self.assertIsNone(case["spaced"]["return_pct"])
        audit = report["account_dependence"]
        self.assertIn("costs_unknown", audit["blocked_by"])
        self.assertEqual(audit["omission_accounts"], 0)
        self.assertIsNone(audit["groups"][0]["overlap"]["opportunity_ceiling"])
        self.assertIsNone(audit["groups"][0]["normal"])

    def test_empty_quarters_and_both_signal_cohorts_remain_visible(self):
        view = market(fixture(count=512))
        rows = {252: [], 400: [], 450: []}
        report = compare(view, rows, split_on=view.sessions[450], allocation="optimize", stop="adverse")
        audit = report["account_dependence"]
        self.assertTrue(all(s["allocation"] == "optimize" for s in report["scenarios"]))
        earlier, later = audit["groups"]
        self.assertEqual(earlier["cohort"], "earlier")
        self.assertEqual(later["cohort"], "later")
        self.assertGreater(earlier["normal"]["quarters"]["cases"], 2)
        self.assertEqual(later["normal"]["quarters"]["cases"], 1)
        for group in (earlier, later):
            self.assertEqual(group["normal"]["issuers"]["cases"], 0)
            self.assertIsNone(group["normal"]["issuers"]["min_net"])
            self.assertEqual(group["normal"]["quarters"]["min_net"], "0")
            self.assertIsNone(group["normal"]["quarters"]["details"][0]["net_win_rate_pct"])
            self.assertEqual(group["doubled"]["control_net"], "0")

    def test_notice_veto_is_not_an_omission_and_grid_does_not_change_results(self):
        view = market(fixture(count=268))
        rows = {252: [vote(view, 252, refit=True)]}
        prior = view.evidence._source.calendar[view.sessions[251]].close.isoformat()
        notice = {"ticker": "XNAS:007.A", "issuer": "CITY", "id": "halt",
                  "published_at": prior, "received_at": prior, "through": str(view.sessions[252])}
        data = {"exchange": "XNAS", "calendar_id": "example", "source_id": "fictional",
                "format": 1, "notices": [notice]}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps(data), encoding="utf8")
            limited = compare(view, rows, notices=path)
            grid = compare(view, rows, notices=path, grid=True, review="second_close")
        self.assertEqual(len(limited["scenarios"]), 2)
        self.assertEqual(len(grid["scenarios"]), 24)
        self.assertEqual(limited["account_dependence"], grid["account_dependence"])
        group = _group(limited)
        self.assertEqual(group["overlap"]["scenarios"], 8)
        self.assertEqual(group["overlap"]["completed"]["appearances"], 4)
        self.assertEqual(group["normal"]["issuers"]["cases"], 0)
        self.assertEqual(group["normal"]["review"], "first_close")

    def test_an_incomplete_trial_withholds_both_cost_ranges(self):
        view = market(fixture(count=268))
        rows = {252: [vote(view, 252, refit=True)]}
        reserve = Account.reserve

        def interrupt(book, current, *args):
            if book.omission and book.terms.multiple == 2:
                book.stop(current.as_of, "missing_session")
            return reserve(book, current, *args)

        with patch.object(Account, "reserve", interrupt):
            audit = compare(view, rows)["account_dependence"]
        self.assertEqual(audit["status"], "incomplete")
        self.assertEqual(audit["blocked_by"], ["incomplete_omission"])
        self.assertIsNone(audit["groups"][0]["doubled"])
        self.assertIsNone(audit["groups"][0]["normal"])
        self.assertEqual(audit["interrupted"]["halt"]["reason"], "missing_session")

    def test_change_to_inputs_or_control_before_omission_rejects_comparison(self):
        from stock_pick_lab.account_dependence import Dependence

        review = Dependence.review
        for field in ("ledger", "calendar", "estimate"):
            view = market(fixture(count=269))
            rows = {252: [vote(view, 252, refit=True)]}

            def change(audit, pairs, which=field):
                if which == "ledger":
                    pairs[0].books["spaced"]._digest.update(b"altered")
                elif which == "calendar":
                    audit.market.evidence._source.profile["calendar_id"] = "different"
                else:
                    audit.offers["swing"][252][0]["expected_gross"] += .001
                return review(audit, pairs)

            with (self.subTest(field=field), patch.object(Dependence, "review", change),
                  self.assertRaisesRegex(ValueError, "reproduce|Changed")):
                compare(view, rows)

    def test_hidden_trial_outcomes_and_calendar_gaps_are_never_used_for_selection(self):
        view = market(fixture(count=270))
        rows = {252: [dict(vote(view, 252, refit=True), isolated={"normal": {"win": True}})]}
        reserve = Account.reserve

        def inspect(book, current, candidates, *args):
            for row in candidates:
                self.assertNotIn("isolated", row)
                self.assertNotIn("spacing_models", row)
            return reserve(book, current, candidates, *args)

        with patch.object(Account, "reserve", inspect):
            first = compare(view, rows)
            rows[252][0]["isolated"]["normal"]["win"] = False
            self.assertEqual(first, compare(view, rows))
        with self.assertRaisesRegex(ValueError, "explicit"):
            compare(view, rows, study="yes")
