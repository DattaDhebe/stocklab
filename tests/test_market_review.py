"""Review fixed market timing comparisons with fictional, independently funded accounts."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product

from stock_pick_lab.economics import _Terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_funding import _account_checks
from stock_pick_lab.market_review import market_review
from tests.test_horizon_account_metrics import sale
from tests.test_horizon_funding import market, offer
from tests.test_market_filter import panel, study


def account(due, outcomes, drawdown, *, multiple=1, vetoes=0, venue="XLON"):
    terms = _Terms(12, Decimal(1), 1, 0, 0, multiple)
    book = Account(Decimal(100000), terms, "rank", False, {}, "original", 0)
    day = due - timedelta(days=100)
    for index, pnl in enumerate(outcomes):
        offset = (day - date(2025, 2, 3)).days + index
        book.sales.append(sale(offset, pnl, ticker=venue + ":007"))
    book.last, book.days = due, 100
    book.drawdown = Fraction(drawdown)
    book.considered, book.reserved = 5, len(outcomes)
    book.reasons.update(original_rejection=1, issuer_notice=1, market_refused=vetoes,
                        budget_limit=3 - vetoes - book.reserved)
    with localcontext(prec=180):
        book.cash = book.equity = sum((r["net_pnl"] for r in book.sales), book.initial)
    return book


def case(cohort="earlier", costs="normal", horizon="swing", *, review="first_close", venue="XLON",
         original=("20", "-4", "-8"), prior=("20", "-4"), same=("15", "-5"), drawdown=".01"):
    start = date(2021 if cohort == "earlier" else 2024, 3, 1)
    due = start + timedelta(days=100)
    result = {
        "cohort": cohort, "costs": costs, "horizon": horizon, "allocation": "rank", "review": review,
        "stop": "standard", "first_signal": str(start), "last_signal": str(start + timedelta(days=2)),
        "planned_dates": 3, "due": str(due), "complete": False, "market_checks": {},
    }
    multiple = 1 if costs == "normal" else 2
    before = account(due, original, ".02", multiple=multiple, venue=venue)
    result["original"] = before.report(due, 1.)
    for name, outcomes in (("prior_market", prior), ("same_market", same)):
        trial = account(due, outcomes, drawdown, multiple=multiple, vetoes=1, venue=venue)
        result[name] = trial.report(due, 1.)
        result[name + "_vs_original"] = {"checks": _account_checks(before, trial, require_sales=True)}
        result["market_checks"][name] = {"proposals": 3, "allowed": 2, "refused": 1, "unavailable": 0}
        result["market_checks"][name]["attribution"] = {
            "reconciled": True, "original": deepcopy(result["original"]["sales"]),
            "filtered": deepcopy(result[name]["sales"]),
            "decisions": {"total": 3, "allowed": 2, "refused": 1, "unavailable": 0},
        }
    return result


def funding(**options):
    return {"split_on": "2024-01-01", "initial_cash": 100000,
            "notice_input_supplied": options.get("review") != "none",
            "scenarios": [case(*keys, **options) for keys in
                          product(("earlier", "later"), ("normal", "doubled"), ("swing", "positional"))]}


def score(data):
    return market_review(data)["prior_market"]["swing"]


class MarketReviewTests(unittest.TestCase):
    def test_inconsistent_sales_and_missing_reconciliation_never_pass(self):
        for change in ({"wins": 0, "losses": 2}, {"mean_net_pnl": 1e6}, {"profit_factor": -1}):
            data = funding()
            row = data["scenarios"][0]
            row["prior_market"]["sales"].update(change)
            row["market_checks"]["prior_market"]["attribution"]["filtered"].update(change)
            with self.subTest(change=change):
                self.assertEqual(score(data)["status"], "insufficient_evidence")
        for change in (None, {"reconciled": False}, {"reconciled": True}):
            data = funding()
            data["scenarios"][0]["market_checks"]["prior_market"]["attribution"] = change
            self.assertEqual(score(data)["status"], "insufficient_evidence")

    def test_late_observation_keeps_its_own_timing_in_the_full_replay(self):
        data, second = panel()
        second[257]["received_at"] = data["sessions"][258]["open"]
        view = market(data)
        batches = {i: [offer(view, i)] for i in (254, 256, 258)}
        reviewed = market_review(study(view, batches, split_on=view.sessions[258]))
        prior, same = (reviewed[key]["swing"] for key in ("prior_market", "same_market"))
        self.assertIsNone(prior["checks"]["follow_up_positive_net"])
        self.assertTrue(same["checks"]["follow_up_positive_net"])
        self.assertEqual(prior["accounts"]["later_normal"]["unavailable"], 1)
        self.assertTrue(prior["checks"]["doubled_positive_net"])
        self.assertFalse(prior["checks"]["higher_positive_net"])
        self.assertIsNone(prior["checks"]["profit_factor_above_1_5"])

    def test_only_historical_eligibility_on_settled_scenarios(self):
        for venue, review in product(("XLON", "XNAS", "XTKS", "XNSE"), ("first_close", "none")):
            source = funding(venue=venue, review=review)
            saved = deepcopy(source)
            report = market_review(source)
            self.assertEqual(source, saved)
            for timing, horizon in product(("prior_market", "same_market"), ("swing", "positional")):
                result = report[timing][horizon]
                self.assertEqual(result["status"], "met_in_sample")
                self.assertEqual((result["passed"], result["failed"], result["unknown"]), (6, 0, 0))
                self.assertEqual(result["accounts"]["earlier_normal"]["allowed"], 2)
                self.assertIsNone(result["accounts"]["earlier_normal"]["reason"])
            for flag in ("verified_accuracy", "trading_authority", "automatic_promotion"):
                self.assertIs(report[flag], False)
            json.dumps(report, allow_nan=False)

    def test_rejects_worse_primary_even_when_other_grids_or_same_close_look_better(self):
        data = funding()
        data["scenarios"] += [case(review="second_close"), dict(case(), stop="adverse"),
                              dict(case(), allocation="optimize")]
        data["scenarios"][0] = case(prior=("12", "-10"), drawdown=".04")
        report = market_review(data)
        result = report["prior_market"]["swing"]
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed"], 3)
        self.assertFalse(result["checks"]["higher_positive_net"])
        self.assertFalse(result["checks"]["profit_factor_above_1_5"])
        self.assertFalse(result["checks"]["no_higher_drawdown"])
        self.assertEqual(report["prior_market"]["positional"]["status"], "met_in_sample")
        self.assertEqual(report["same_market"]["swing"]["failed"], 1)
        self.assertEqual(market_review(dict(data, scenarios=data["scenarios"][::-1])), report)

    def test_no_replacement_for_stress_or_later_success(self):
        data = funding()
        data["scenarios"][2] = case("earlier", "doubled", prior=("-2", "-8"))
        data["scenarios"][4] = case("later", prior=("1", "-1"))
        checks = score(data)["checks"]
        self.assertFalse(checks["doubled_positive_net"])
        self.assertFalse(checks["follow_up_positive_net"])
        self.assertEqual(score(data)["failed"], 2)
        # Later doubled costs have no vote in this fixed comparison.
        data = funding()
        data["scenarios"][6] = case("later", "doubled", prior=())
        self.assertEqual(score(data)["status"], "met_in_sample")

    def test_rounding_cannot_replace_an_exact_verdict_or_invent_a_loss_denominator(self):
        near = funding(prior=("6.00000000000000000001", "-4"), original=("1", "-1"))
        self.assertEqual(near["scenarios"][0]["prior_market"]["sales"]["profit_factor"], 1.5)
        self.assertTrue(score(near)["checks"]["profit_factor_above_1_5"])
        tie = funding(prior=("6", "-4"), original=("1", "-1"))
        self.assertFalse(score(tie)["checks"]["profit_factor_above_1_5"])
        tiny = funding(prior=("20.000000000000000000001", "-4"), original=("20", "-4"))
        self.assertTrue(score(tiny)["checks"]["higher_positive_net"])
        wins = funding(prior=("15", "3"))
        self.assertIsNone(score(wins)["checks"]["profit_factor_above_1_5"])
        self.assertEqual(score(wins)["status"], "insufficient_evidence")

    def test_missing_inputs_duplicate_or_mismatched_dates_do_not_qualify(self):
        for data in (None, {}, {"scenarios": None}, {"scenarios": [None]},
                     dict(funding(), split_on=None), dict(funding(), split_on="20240101"),
                     dict(funding(), split_on="2025-01-01"), dict(funding(), notice_input_supplied=False)):
            self.assertEqual(score(data)["status"], "insufficient_evidence")
        missing = market_review(dict(funding(), split_on=None))
        self.assertIsNone(missing["split_on"])
        self.assertEqual(missing["prior_market"]["swing"]["accounts"]["earlier_normal"]["reason"],
                         "missing_or_invalid_split")
        for key, value in (("last_signal", "2024-10-30"), ("first_signal", "2021-02-28"),
                           ("planned_dates", True), ("due", "2021-03-02"), ("review", "none")):
            data = funding()
            data["scenarios"][2][key] = value
            with self.subTest(field=key):
                self.assertEqual(score(data)["status"], "insufficient_evidence")
        data = funding()
        data["scenarios"].append(case())
        self.assertEqual(score(data)["unknown"], 4)
        data["scenarios"].pop(4)
        self.assertEqual(score(data)["unknown"], 5)

    def test_unavailable_observation_is_distinct_from_refusal_and_never_qualifies(self):
        for change in ({"unavailable": 1, "refused": 0}, {"allowed": True}, {"refused": -1},
                       {"unavailable": False}, {"allowed": 0}, {"refused": 2}, {"proposals": 4}):
            data = funding()
            data["scenarios"][2]["market_checks"]["prior_market"].update(change)
            report = market_review(data)
            with self.subTest(change=change):
                self.assertIsNone(report["prior_market"]["swing"]["checks"]["doubled_positive_net"])
                self.assertEqual(report["same_market"]["swing"]["passed"], 6)
        data = funding()
        info = data["scenarios"][2]["market_checks"]["prior_market"]
        info.update(unavailable=1, refused=0)
        data["scenarios"][2]["prior_market"]["reasons"].update(market_unavailable=1, market_refused=0)
        summary = score(data)["accounts"]["earlier_doubled"]
        self.assertEqual(summary["unavailable"], 1)
        self.assertEqual(summary["reason"], "market_evidence_unavailable")

    def test_idle_unsettled_and_inconsistent_balances_are_never_a_pass(self):
        for empty in (funding(original=()), funding(prior=())):
            self.assertEqual(score(empty)["status"], "insufficient_evidence")
        changes = (("complete", 1), ("halt", {"reason": "missing_session"}), ("pending_orders", 1),
                   ("open_positions", 1), ("unresolved", 1), ("ending_cash", 100000),
                   ("reserved", 6), ("considered", 9), ("unfilled", 1), ("max_drawdown_pct", float("inf")),
                   ("last_valued", "2024-06-05"), ("sales", {}))
        for name, (key, value) in product(("original", "prior_market"), changes):
            data = funding()
            data["scenarios"][4][name][key] = value
            with self.subTest(name=name, field=key):
                self.assertIsNone(score(data)["checks"]["follow_up_positive_net"])

    def test_no_regrading_missing_boolean_or_conflicting_flags_from_displays(self):
        for field, value in (("positive_net", 1), ("higher_net", False), ("positive_expectancy", False),
                             ("profit_factor_above_1_5", False), ("no_higher_drawdown", False)):
            data = funding()
            data["scenarios"][0]["prior_market_vs_original"]["checks"][field] = value
            with self.subTest(name=field):
                self.assertEqual(score(data)["status"], "insufficient_evidence")
        data = funding()
        del data["scenarios"][4]["prior_market_vs_original"]
        self.assertEqual(score(data)["unknown"], 1)

    def test_flat_net_and_changed_eligibility_cannot_masquerade_as_improvement(self):
        data = funding()
        follow = data["scenarios"][4] = case("later", prior=("4", "-4"))
        follow["prior_market_vs_original"]["checks"].update(positive_net=True, positive_expectancy=True)
        self.assertIsNone(score(data)["checks"]["follow_up_positive_net"])
        for target, replacement in (("issuer_notice", "budget_limit"), ("original_rejection", "budget_limit")):
            data = funding()
            reasons = data["scenarios"][0]["prior_market"]["reasons"]
            reasons[target] -= 1
            reasons[replacement] += 1
            with self.subTest(reason=target):
                self.assertEqual(score(data)["status"], "insufficient_evidence")

    def test_doubling_charges_cannot_change_market_evidence_on_the_same_dates(self):
        data = funding()
        stress = data["scenarios"][2]
        stress["market_checks"]["prior_market"].update(allowed=3, refused=0)
        stress["prior_market"]["reasons"].update(market_refused=0, budget_limit=1)
        self.assertEqual(score(data)["status"], "insufficient_evidence")
