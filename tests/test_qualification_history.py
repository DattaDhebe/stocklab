"""Fictional eligibility histories, annual ordering and same-date comparisons."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal as D

from stock_pick_lab.cash_fit import Inputs
from stock_pick_lab.cash_leaders import freeze
from stock_pick_lab.economics import _terms
from stock_pick_lab.paired_replay import _plans
from stock_pick_lab.qualification_history import QualificationStudy, checked_history
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer

_COSTS = ("normal", "doubled")
_DAYS = tuple(date(2016, 1, 1) + timedelta(days=i) for i in range(2600))


def proposal(symbol, amount, issuer=None, model="two_stage", multiplier="1", stress=None):
    row = {"ticker": symbol, "issuer": issuer or symbol, "screen_rank": 4}
    size = {k: {"quantity": 1} for k in _COSTS}
    x = Inputs((D(0),) * 6, (D(0),) * 6, D(multiplier), D("0.2"))
    estimates = {k: {"direct": D(amount), model: D(value)}
                 for k, value in zip(_COSTS, (amount, stress or amount), strict=True)}
    return row, None, size, dict.fromkeys(_COSTS, x), {}, estimates, None


def project(study, i, proposals):
    decision = freeze(study.days[i], study.challenger, (
        (r["ticker"], rank, s["normal"]["quantity"], s["doubled"]["quantity"], f["normal"], f["doubled"])
        for r, rank, s, _, _, f, _ in proposals))
    return study.freeze(i, proposals, decision)


def settle(study, i, proposals, cash):
    # Each element can be a cash amount, a known refusal or an unknown sale.
    orders = {k: [] for k in _COSTS}
    for (row, *_), pair in zip(proposals, cash, strict=True):
        for key, value in zip(_COSTS, pair, strict=True):
            status = value if isinstance(value, str) else "completed"
            orders[key].append({"ticker": row["ticker"], "status": status,
                                "net": D(value) if status == "completed" else None})
    study.settle(i, orders)


def batch(study, i, proposals, values):
    result = project(study, i, proposals)
    settle(study, i, proposals, values)
    return result


def track():
    return QualificationStudy("two_stage", _DAYS, _DAYS[1500], _DAYS[2200], 5)


def trained():
    study = track()
    batch(study, 0, [], [])
    for i in range(90, 1390, 10):
        offers = [proposal("B", 3, multiplier="2"), proposal("A", 2), proposal("C", 2, multiplier="3")]
        batch(study, i, offers, [(-10, -9), (20, 19), ("unfilled", "unfilled")])
    return study


class HistoryTests(unittest.TestCase):
    def test_previously_unselected_issuer_survives_rename_and_every_eligible_repeat_counts(self):
        s = track()
        batch(s, 1409, [proposal("EXP", 3)], [(0, 0)])
        first = [proposal("B", 30), proposal("OLD", 1, "CO"), proposal("BAD", 1, stress="-4")]
        batch(s, 1410, first, [(1, 2)] * 3)
        batch(s, 1440, [proposal("OLD", 3, "CO")], [(1, 2)])
        today = [proposal("NEW", 3, "CO"), proposal("BAD", 1), proposal("EXP", 1)]
        row = batch(s, 1500, today, [(1, 2)] * 3)
        self.assertEqual(row["status"], "unscored")
        self.assertEqual(row["qualifiers"], 3)
        self.assertEqual(row["repeats"], 1)
        self.assertEqual(row["prior_counts"], {"NEW": 2, "BAD": 0, "EXP": 0})
        self.assertEqual(batch(s, 1501, today, [(1, 2)] * 3)["prior_counts"]["NEW"], 2)

    def test_gaps_are_not_zero_and_empty_dates_do_not_restart_the_clock(self):
        s = track()
        batch(s, 1210, [], [])
        s.missing(1410)
        batch(s, 1499, [], [])
        a = [proposal("A", 1)]
        self.assertEqual(batch(s, 1500, a, [(1, 2)])["status"], "warmup")
        row = batch(s, 1501, a, [(1, 2)])
        self.assertEqual(row["prior_counts"], {"A": 1})
        self.assertEqual(set(row["chosen"].values()), {"A"})
        with self.assertRaises(ValueError):
            project(s, 1501, [])

    def test_unscored_forecasts_invalidate_the_next_window_but_zero_size_does_not(self):
        s = track()
        batch(s, 1200, [], [])
        missing = proposal("A", 1)
        missing[5]["normal"] = None
        self.assertEqual(batch(s, 1410, [missing], [(1, 2)])["status"], "unscored")
        missing[2]["normal"]["quantity"] = 0
        batch(s, 1440, [missing], [("unallocated", 0)])
        a = [proposal("B", 1)]
        self.assertEqual(batch(s, 1500, a, [(1, 1)])["status"], "warmup")
        self.assertEqual(batch(s, 1501, a, [(1, 1)])["status"], "comparison")

    def test_purged_date_balanced_corrections_never_replay_today_as_training(self):
        s = trained()
        pair = [proposal("B", "2.00000000000000000000000000001", multiplier="2"), proposal("A", 2)]
        before = batch(s, 1500, pair, [(1, 1), (2, "unresolved")])
        self.assertEqual(before["status"], "comparison")
        self.assertEqual(before["chosen"]["largest"], "B")
        self.assertEqual(before["chosen"]["relative"], "A")
        self.assertEqual(before["chosen"]["history"], "A")
        self.assertEqual(before["support"]["dates"], 129)
        self.assertLess(before["support"]["last_due"], before["support"]["cutoff"])
        self.assertEqual(before["support"]["observations"], 387)
        self.assertEqual(before["support"]["span_days"], 1280)
        self.assertEqual(before["support"]["unresolved_dates"], 0)
        # A purchase refusal is a known zero. An unpriced sale excludes the entire date from fitting.
        batch(s, 1501, pair, [("unfilled", "unfilled"), (4, 3)])
        later = project(s, 1900, pair)
        self.assertEqual(later["support"]["dates"], 131)
        self.assertEqual(later["support"]["unresolved_dates"], 1)
        self.assertEqual(later["support"]["observations"], 392)
        self.assertNotEqual(before["support"]["fit_id"], later["support"]["fit_id"])

    def test_strict_january_cutoff_and_exact_tie_break_on_fresh_names(self):
        s = trained()
        day = _DAYS.index(date(2021, 1, 1))
        same = [proposal("B", 2), proposal("A", 2)]
        before = batch(s, day - 90, same, [(5, 5), (0, 0)])
        at = batch(s, day, same, [(1, 1), (0, 0)])
        self.assertEqual(before["chosen"]["fresh"], "A")
        self.assertEqual(at["chosen"]["fresh"], "A")
        self.assertEqual(at["support"]["dates"], 130)
        self.assertLess(at["support"]["last_due"], str(_DAYS[day]))
        self.assertEqual(batch(s, day + 365, same, [(1, 1), (2, 2)])["support"]["dates"], 132)

    def test_outcomes_cannot_change_frozen_choices_or_conceal_unresolved_pairs(self):
        s = trained()
        proposals = [proposal("B", 3, multiplier="2"), proposal("A", 2)]
        batch(s, 1500, proposals, [(0, 0), (3, "unresolved")])
        batch(s, 1501, proposals, [("unfilled", 1), (-1, -3)])
        batch(s, 1502, [], [])
        period = s.periods()["released"]
        self.assertEqual((period["scheduled_dates"], period["comparison_dates"], period["competing_dates"]),
                         (3, 3, 2))
        normal = period["costs"]["normal"]
        self.assertEqual(normal["rules"]["largest"]["unfilled"], 1)
        self.assertEqual(normal["rules"]["history"]["repeats"], 1)
        self.assertEqual(normal["rules"]["history"]["wins"], 1)
        self.assertEqual(normal["rules"]["history"]["win_rate_pct"], 50.)
        delta = normal["comparisons"]["largest"]
        self.assertEqual((delta["better"], delta["worse"], delta["different"]), (1, 1, 2))
        self.assertEqual((delta["net_difference"], delta["without_best_date"]), (2., -1.))
        stress = period["costs"]["doubled"]["comparisons"]["largest"]
        self.assertEqual((stress["unknown"], stress["net_difference"]), (1, -4.))
        self.assertIsNone(stress["complete_difference"])
        self.assertIsNone(stress["paired"]["mean_excess"])
        self.assertIsNone(normal["comparisons"]["relative"]["net_difference"])

    def test_withheld_qualifiers_remain_history_even_without_settlement(self):
        s = trained()
        batch(s, 2199, [proposal("A", 1)], [("pending", "pending")])
        row = batch(s, 2200, [proposal("A", 5), proposal("B", 1)], [(1, 1), (2, 2)])
        self.assertEqual(row["chosen"]["fresh"], "B")
        self.assertEqual(row["prior_counts"], {"A": 1, "B": 0})
        self.assertEqual(s.periods()["withheld"]["costs"]["normal"]["rules"]["history"]["unknown"], 1)
        self.assertEqual(s.periods()["later"]["scheduled_dates"], 1)

    def test_missing_history_and_sparse_fits_do_not_create_a_ranked_set(self):
        s = track()
        s.missing(1500)
        rows = [proposal("A", 5), proposal("B", 1)]
        row = batch(s, 1591, rows, [(1, 2), (3, 4)])
        self.assertFalse(row["support"]["ready"])
        self.assertEqual(row["chosen"], {})
        self.assertEqual(s.periods()["released"]["comparison_dates"], 0)
        self.assertEqual(s.periods()["released"]["scheduled_dates"], 2)


class FundedHistoryTests(unittest.TestCase):
    def book(self, raw, *, limit=5):
        v = market(raw)
        days = tuple(v.evidence._source.calendar)
        terms = {k: _terms(v, None, 100000, j) for j, k in enumerate(_COSTS, 1)}
        s = QualificationStudy("two_stage", days, days[340], days[344], limit)
        batch(s, 242, [], [])
        for i in (342, 346):
            item = list(proposal("A", 1))
            row = item[0] = dict(offer(v, i))
            row.pop("expected_gross")
            view = v.at(i).market(selector="full")
            plans = _plans(view, [row], terms, 100000)
            item[2] = {k: plans[k][row["ticker"]] for k in _COSTS}
            batch(s, i, [tuple(item)], [(1, 1)])
        return s.finish(v, terms, 100000, "ab" * 32, "ef" * 32, None, False)

    def test_interrupted_account_retains_the_last_common_close_without_selling(self):
        raw = fixture(count=440)
        raw["bars"][2 * 344]["received_at"] = raw["sessions"][345]["open"]
        study = self.book(raw)
        full = study["funded"]["continuous"]
        shared = full["common"]["all"]
        self.assertEqual(shared["through"], raw["sessions"][343]["date"])
        base = shared["costs"]["normal"]["largest"]
        self.assertEqual((base["open_positions"], base["completed"], base["realized"]), (1, 0, 0.))
        self.assertNotEqual(base["held"], 0.)
        self.assertAlmostEqual(base["held"] + 100000, base["equity"])
        self.assertIsNone(full["costs"]["normal"]["accounts"]["history"]["return_pct"])
        self.assertTrue(study["funded"]["restart"]["costs"]["normal"]["accounts"]["history"]["complete"])

    def test_hidden_history_preserves_frozen_ids_and_ledger_and_detects_changes(self):
        raw = fixture(count=440)
        a, b = self.book(raw), self.book(raw, limit=0)
        self.assertEqual(a["review_id"], b["review_id"])
        self.assertNotEqual(a["details_id"], b["details_id"])
        self.assertEqual(b["funded"]["continuous"]["last_decisions"], [])
        self.assertFalse(a["verified_accuracy"] or a["trading_authority"] or a["automatic_promotion"])
        full = {"context": a["context"], "study_id": a["study_id"], "qualification_history": a,
                "two_stage_cash": {"review_id": a["cash_review_id"]}}
        self.assertEqual(checked_history(json.loads(json.dumps(full))), a)
        forged = deepcopy(full)
        forged["qualification_history"]["periods"]["later"]["comparison_dates"] += 1
        with self.assertRaises(ValueError):
            checked_history(forged)
