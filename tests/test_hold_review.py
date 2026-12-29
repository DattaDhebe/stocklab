"""Synthetic fifth-close exit decisions. No input is a real trade."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal as D

from stock_pick_lab.cash_reservations import Offer, compare_reservations
from stock_pick_lab.economics import _terms
from stock_pick_lab.hold_review import (
    Annual,
    HoldStudy,
    Pair,
    Snapshot,
    _Scores,
    checked_hold,
    observe,
    paired_paths,
)
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.paired_replay import _plans
from stock_pick_lab.sale_integrity import verify_funded
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer


def setup(raw, i=252):
    v = market(raw)
    row = dict(offer(v, i), cash="kept")
    row.pop("expected_gross")
    terms = {k: _terms(v, None, 100000, n) for n, k in enumerate(("normal", "doubled"), 1)}
    sizes = _plans(v.at(i).market(selector="full"), [row], terms, 100000)
    plans = {k: sizes[k][row["ticker"]] for k in terms}
    return v, row, terms, plans


def position(raw):
    v, row, terms, plans = setup(raw)
    pos = HorizonPosition(row, v.sessions[252], v.sessions[253:268], terms["normal"], plans["normal"], row["levels"])
    return v, pos


def advance(v, pos, j):
    return pos.advance(v.at(j).market(selector="full"))


class ReviewTests(unittest.TestCase):
    def test_review_is_after_five_actual_marks_and_never_sells_at_the_close(self):
        v, pos = position(fixture(count=270))
        for j in range(253, 257):
            self.assertEqual(advance(v, pos, j)["status"], "holding")
            self.assertIsNone(observe(pos))
            with self.assertRaises(ValueError):
                pos.request_review()
        advance(v, pos, 257)
        x = observe(pos)
        self.assertEqual(len(x), 8)
        self.assertGreater(x[0], 0)
        self.assertEqual(x[-1], 0)
        pos.request_review()
        with self.assertRaises(ValueError):
            pos.request_review()
        self.assertEqual(pos.proceeds, 0)
        result = advance(v, pos, 258)
        self.assertEqual(result["reason"], "review_exit")
        self.assertEqual(result["day"], str(v.sessions[258]))
        verify_funded(pos, result)
        with self.assertRaises(ValueError):
            pos.request_review()

    def test_blocked_open_retries_but_a_stop_or_target_takes_precedence(self):
        for change, reason, j in (({"volume": 1}, "review_exit", 259),
                                  ({"open": 100, "low": 97}, "stop", 258),
                                  ({"open": 170, "high": 172}, "target", 258)):
            raw = fixture(count=270)
            raw["bars"][2 * 258].update(change)
            v, pos = position(raw)
            for i in range(253, 258):
                advance(v, pos, i)
            pos.request_review()
            for i in range(258, j + 1):
                result = advance(v, pos, i)
            self.assertEqual(result["reason"], reason)
            self.assertEqual(len(pos._lot.review_blocks), j - 258)
            verify_funded(pos, result)

    def test_pending_target_or_illiquid_fifth_bar_gets_no_review(self):
        for adjustment in ({"volume": 0}, {"volume": 1, "high": 180}):
            raw = fixture(count=270)
            raw["bars"][2 * 257].update(adjustment)
            v, pos = position(raw)
            for i in range(253, 258):
                advance(v, pos, i)
            self.assertIsNone(observe(pos))
            with self.assertRaises(ValueError):
                pos.request_review()

    def test_late_price_cannot_rewrite_the_choice_or_become_a_flat_return(self):
        raw = fixture(count=270)
        def pair():
            v, row, terms, plans = setup(raw)
            return paired_paths(v.sessions[252], v.sessions[253:268], row, terms["normal"],
                                plans["normal"], lambda day: v.at(v.sessions.index(day)).market(selector="full"))

        good = pair()
        self.assertGreater(good.hold, good.early)
        raw["bars"][2 * 259]["received_at"] = raw["sessions"][260]["open"]
        gap = pair()
        self.assertEqual(gap.features, good.features)
        self.assertEqual(gap.early, good.early)
        self.assertIsNone(gap.hold)

    def test_missing_fifth_mark_stays_in_the_original_proposal_count(self):
        raw = fixture(count=270)
        raw["bars"][2 * 257]["received_at"] = raw["sessions"][258]["open"]
        v, row, terms, sizes = setup(raw)
        study = HoldStudy(v, v.sessions, terms, v.sessions[250], v.sessions[251], 0, 100000)
        study.record(252, "swing", [(row, 1, sizes)])
        result = study.periods["later"]["swing"]["normal"].report()
        self.assertEqual(result["proposals"], 1)
        self.assertEqual(result["before_review"]["unresolved"], 1)
        self.assertEqual(result["reviews"], 0)

    def test_blocked_request_leaves_the_original_intraday_stop_in_force(self):
        raw = fixture(count=270)
        raw["bars"][2 * 258].update(low=80, volume=1)
        v, pos = position(raw)
        for i in range(253, 258):
            advance(v, pos, i)
        pos.request_review()
        result = advance(v, pos, 258)
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["attempts"][-1]["reason"], "stop")
        self.assertEqual(result["attempts"][-1]["blocked_by"], "volume")
        self.assertEqual(pos.proceeds, 0)


class AnnualTests(unittest.TestCase):
    def test_changed_decisions_keep_ordinary_gains_and_unknowns_out_of_the_mean(self):
        x = (D(1),) * 8
        beta = {k: (D(y),) + (D(0),) * 8 for k, y in
                (("ordinary", 0), ("downside", -3), ("distance", -1), ("distance_downside", 1))}
        snap = Snapshot({"ready": True}, D(2), beta)
        scores = _Scores()
        scores.add(snap, [Pair(x, D(-8), D(-2)), Pair(x, None, D(1))])
        scores.add(snap, [Pair(x, D(2), D(1))] * 3)
        rep = scores.report()
        self.assertEqual(rep["policies"]["ordinary"]["requests"], 0)
        self.assertEqual(rep["policies"]["distance"]["requests"], 5)
        self.assertEqual(rep["policies"]["distance"]["changed_unknown"], 1)
        self.assertEqual(rep["policies"]["downside"]["net_change_bps"], 2.5)
        self.assertEqual(rep["policies"]["distance_downside"]["changed_better"], 3)
        self.assertNotIn("downside", rep["mean_absolute_error_bps"])

    def test_downside_is_applied_to_each_path_only_during_training(self):
        item = Pair((D(1),) * 8, D(-100), D(10))
        self.assertEqual(item.label("ordinary"), -110)
        self.assertEqual(item.label("downside"), -160)
        self.assertEqual(item.inputs("ordinary")[5], 1)
        self.assertEqual(item.inputs("distance")[5], -4)
        self.assertIsNone(Pair(item.features, None, D(1)).label("ordinary"))
        with self.assertRaises(ValueError):
            Pair((D(11),) * 8, D(1), D(-1)).inputs("distance")

    def test_signal_year_lock_excludes_windows_due_on_new_year_and_weights_dates_equally(self):
        fit = Annual()
        x = (D(1),) * 8
        for i in range(121):
            day = date(2019, 1, 1) + timedelta(days=10 * i)
            fit.stage(day, day + timedelta(days=15), [Pair(x, D(2), D(0)), Pair(x, D(-1), D(0))] * (1 + i % 2))
        fit.stage(date(2024, 12, 17), date(2025, 1, 1), [Pair(x, D(999), D(0))])
        frozen = fit.freeze(date(2025, 1, 1))
        self.assertTrue(frozen.ready)
        self.assertEqual(frozen.support["dates"], 121)
        self.assertAlmostEqual(float(frozen.mean), .5)
        self.assertIs(frozen, fit.freeze(date(2025, 12, 31)))
        later = fit.freeze(date(2026, 1, 1))
        self.assertGreater(later.mean, 8)
        self.assertAlmostEqual(float(frozen.predict("ordinary", x)), .5)
        self.assertAlmostEqual(float(frozen.predict("downside", x)), .25)

    def test_small_sample_and_incomplete_observations_never_authorize_a_fit(self):
        fit = Annual()
        fit.stage(date(2024, 1, 1), date(2024, 1, 16), [Pair((D(1),) * 8, D(1), None)])
        frozen = fit.freeze(date(2025, 1, 1))
        self.assertFalse(frozen.ready)
        self.assertEqual(frozen.support["observations"], 0)
        self.assertIsNone(frozen.predict("ordinary", (D(1),) * 8))


def scenario(raw, limit=3):
    v, row, terms, plans = setup(raw, 342)
    days = v.sessions
    sizes = tuple(plans[c]["quantity"] for c in terms)
    schedule = {252: {}, 342: {h: {"challenger": Offer(h, row, sizes, (D(10), D(8)))}
                               for h in ("swing", "positional")}}
    split = days[342]
    control = compare_reservations(v, days, schedule, terms, 100000, split, "two_stage", "11"*32, limit,
                                   study_id="22"*32)
    study = HoldStudy(v, days, terms, days[252], split, limit, 100000)
    study.record(342, "swing", [(row, 1, plans, {}, {}, {}, {})])
    study.record(342, "positional", [(row, 1, plans, {}, {}, {}, {})])
    return control, study.finish(schedule, control, None)


class FundedTests(unittest.TestCase):
    def test_every_original_account_matches_the_frozen_comparison(self):
        control, report = scenario(fixture(count=440))
        self.assertTrue(report["synthetic"])
        self.assertFalse(report["verified_accuracy"] or report["automatic_promotion"] or report["trading_authority"])
        self.assertEqual(report["control_count"], 16)
        for name, window in report["funded"].items():
            for h, table in window.items():
                for group in ("costs", "adverse_costs"):
                    for cost, case in table[group].items():
                        accounts = case["accounts"]
                        baseline = control["windows"][name][group][cost]["accounts"][h]
                        self.assertEqual(accounts["original"]["ledger_id"], baseline["ledger_id"])
                        self.assertEqual(accounts["ordinary"]["ledger_id"], baseline["ledger_id"])
                        self.assertEqual(accounts["all"]["review_sales"], 1)
                        self.assertEqual(accounts["all"]["reviews"], 1)
                        self.assertNotEqual(accounts["all"]["ledger_id"], baseline["ledger_id"])
                        self.assertIsNotNone(case["common"]["through"])
        full = {"hold_review": report, "cash_reservations": control, "context": report["context"],
                "study_id": control["study_id"]}
        self.assertEqual(checked_hold(json.loads(json.dumps(full))), report)
        bad = deepcopy(full)
        bad["hold_review"]["control_count"] = 15
        with self.assertRaises(ValueError):
            checked_hold(bad)

    def test_earlier_sales_cannot_extend_the_common_comparison_through_a_gap(self):
        raw = fixture(count=440)
        raw["bars"][2 * 349]["received_at"] = raw["sessions"][350]["open"]
        _, rep = scenario(raw)
        case = rep["funded"]["restart"]["swing"]["costs"]["normal"]
        self.assertEqual(case["common"]["through"], raw["sessions"][348]["date"])
        self.assertIsNone(case["accounts"]["original"]["return_pct"])
        self.assertTrue(case["accounts"]["all"]["complete"])
        self.assertIsNone(case["accounts"]["all"]["edge_vs_original_pp"])
