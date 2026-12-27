"""Matched comparisons and uncertainty about interrupted historical simulations."""

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from itertools import product

from stock_pick_lab.horizon_recovery_metrics import RecoveryMetrics
from stock_pick_lab.horizon_walk import WalkForward

DAY = date(2023, 12, 28)
NEXT = date(2024, 1, 9)
FROZEN = {"profit_probability": .4, "profit_probability_exact": "0.4", "profit_prior": .45,
          "sale_rise_probability": .6, "sale_rise_probability_exact": "0.6", "sale_rise_prior": .5,
          "expected_gross": .02, "gross_prior": .01, "judgment": "below_prior"}
LOSS = {"status": "completed", "reason": "time", "net_pnl": -10, "net_return": -.01,
        "gross_return": .002, "win": False, "sale_rise": True}
GAIN = dict(LOSS, reason="target", net_pnl=6, net_return=.006, win=True)
UNKNOWN = {"status": "unresolved", "reason": "opening_unknown"}
REFUSED = {"status": "unfilled", "reason": "open_gap"}
BLOCKED = {"status": "skipped", "reason": "prior_volume"}


def decision(day, forecast=FROZEN, profit=None, rise=".7", warm=False):
    walk = WalkForward()
    if not warm:
        walk.begin(date(day.year - 1, 1, 1))
    walk.begin(day)
    result = walk.project(.6, .55, forecast)
    if profit is None:
        return result
    score = dict(result.models["original"], profit=Decimal(profit), sale_rise=Decimal(rise))
    return replace(result, status="adjusted", through=day - timedelta(days=1),
                   sales=300, dates=120, models=dict(result.models, score=score))


def view(normal=LOSS, doubled=LOSS, complete=True):
    return {"coverage": {"complete": complete}, "normal": normal, "doubled": doubled}


def gap(normal, doubled=UNKNOWN):
    return {"first_gap": "2024-01-18", "reason": "missing_bar", "normal": normal, "doubled": doubled}


class RecoveryTests(unittest.TestCase):
    def test_changed_denominator_and_changed_fit_remain_separable_by_year_and_cost(self):
        audit = RecoveryMetrics()
        first = decision(DAY, warm=True)
        audit.add(DAY, FROZEN, first, first, view(LOSS, REFUSED), None)
        later = dict(FROZEN, profit_prior=.55)
        audit.add(NEXT, later, decision(NEXT, later), decision(NEXT, later, ".65"),
                  view(LOSS, LOSS, False), gap(GAIN, LOSS))
        report = audit.report()
        json.dumps(report, allow_nan=False)
        self.assertEqual((report["mature"], report["interrupted"]), (2, 1))
        self.assertEqual(report["states"]["earlier"]["warmup_year"], 1)
        self.assertEqual(report["states"]["earlier"]["insufficient_history"], 1)
        self.assertEqual(report["states"]["refit"]["adjusted"], 1)
        self.assertFalse(report["automatic_promotion"])
        base, expanded = (report["normal"][k] for k in ("original", "expanded"))
        self.assertEqual((base["completed"], base["wins"], base["sale_rises"]), (1, 0, 1))
        self.assertEqual((expanded["completed"], expanded["wins"], expanded["sale_rises"]), (2, 1, 2))
        self.assertEqual(expanded["support"], {"both": 0, "neither": 1, "refit_only": 1, "earlier_only": 0})
        self.assertAlmostEqual(expanded["models"]["prior"]["profit"]["brier"], .45 ** 2)
        self.assertEqual(base["models"]["earlier"]["profit"]["brier"], .16)
        self.assertEqual(expanded["models"]["earlier"]["profit"]["brier"], .26)
        self.assertEqual(expanded["models"]["earlier"], expanded["models"]["frozen"])
        self.assertAlmostEqual(expanded["models"]["refit"]["profit"]["brier"], (.16 + .35 ** 2) / 2)
        self.assertEqual(report["doubled"]["expanded"]["wins"], 0)
        self.assertEqual(report["doubled"]["original"]["unfilled"], 1)
        self.assertEqual(report["by_signal_year"]["2023"]["normal"]["expanded"], base)
        year = report["by_signal_year"]["2024"]["normal"]
        self.assertEqual(year["original"]["completed"], 0)
        self.assertEqual(year["expanded"]["models"]["refit"]["profit"]["correct_positive_calls"], 1)
        self.assertEqual(year["expanded"]["refit_minus_earlier"]["profit"]["upper"],
                         year["expanded"]["refit_minus_earlier"]["profit"]["observed"])
        expanded["models"]["refit"]["profit"]["scored"] = -1
        self.assertEqual(audit.report()["normal"]["expanded"]["models"]["refit"]["profit"]["scored"], 2)

    def test_bounds_match_all_possible_sale_subsets_and_binary_labels(self):
        audit = RecoveryMetrics()
        terms = [(".80", ".20"), (".10", ".70"), (".60", ".59")]
        for i, (before, after) in enumerate(terms):
            a = decision(NEXT, profit=before)
            b = decision(NEXT, profit=after)
            if i == 0:
                audit.add(NEXT, FROZEN, a, b, view(GAIN), None)
            elif i == 1:
                audit.add(NEXT, FROZEN, a, b, view(UNKNOWN), None)
            else:
                audit.add(NEXT, FROZEN, a, b, view(complete=False), gap(dict(UNKNOWN, reason="sale_unknown")))
        for refused in (REFUSED, BLOCKED):
            audit.add(NEXT, FROZEN, decision(NEXT, profit="1"), decision(NEXT, profit="0"),
                      view(complete=False), gap(refused))
        changes = []
        for outcomes in product((None, 0, 1), repeat=2):
            diffs = [(float(b) - y) ** 2 - (float(a) - y) ** 2
                     for (a, b), y in zip(terms, (1, *outcomes), strict=True) if y is not None]
            changes.append(sum(diffs) / len(diffs))
        normal = audit.report()["normal"]
        sample = normal["expanded"]
        self.assertEqual(sample["support"]["both"], 1)
        self.assertEqual((sample["unresolved"], sample["skipped"], sample["unfilled"]), (2, 1, 1))
        self.assertEqual(normal["original"]["unresolved"], 1)
        self.assertEqual(normal["interrupted"]["reasons"]["unresolved"], {"sale_unknown": 1})
        self.assertEqual(normal["interrupted"]["reasons"]["unfilled"], {"open_gap": 1})
        self.assertEqual(normal["interrupted"]["statuses"]["skipped"], 1)
        delta = sample["refit_minus_earlier"]["profit"]
        self.assertAlmostEqual(delta["lower"], min(changes))
        self.assertAlmostEqual(delta["upper"], max(changes))
        self.assertEqual(delta["observed"], .6)
        self.assertEqual(sample["refit_minus_earlier"]["sale_rise"]["lower"], 0)

    def test_same_gap_reason_can_interrupt_an_order_or_a_holding(self):
        audit = RecoveryMetrics()
        model = decision(NEXT)
        early = dict(UNKNOWN, reason="calendar_unavailable", entry=None)
        late = dict(early, entry=14.0)
        audit.add(NEXT, FROZEN, model, model, view(complete=False), gap(late, early))
        report = audit.report()
        self.assertEqual(report["normal"]["interrupted"]["unresolved_by_stage"],
                         {"before_entry": 0, "holding": 1})
        self.assertEqual(report["doubled"]["interrupted"]["unresolved_by_stage"],
                         {"before_entry": 1, "holding": 0})

    def test_empty_abstentions_and_unknown_only_never_create_an_observed_rate(self):
        audit = RecoveryMetrics()
        empty = audit.report()["normal"]["expanded"]
        self.assertIsNone(empty["models"]["prior"]["sale_rise"]["brier"])
        self.assertIsNone(empty["refit_minus_earlier"]["profit"]["lower"])
        abstain = {"judgment": "abstained"}
        missing = decision(NEXT, abstain)
        audit.add(NEXT, abstain, missing, missing, view(GAIN), None)
        audit.add(NEXT, FROZEN, decision(NEXT, profit=".6"), decision(NEXT),
                  view(complete=False), gap(UNKNOWN))
        sample = audit.report()["normal"]["expanded"]
        self.assertEqual((sample["abstained"], sample["completed_without_model"], sample["completed"]), (1, 1, 0))
        self.assertEqual(sample["raw_statuses"]["completed"], 1)
        self.assertIsNone(sample["models"]["frozen"]["profit"]["precision"])
        self.assertEqual(sample["refit_minus_earlier"]["profit"], {"observed": None, "lower": -.2, "upper": .2})

    def test_calls_use_exact_forecast_and_tiny_differences_survive_subtraction(self):
        forecast = dict(FROZEN, profit_probability=.5, profit_probability_exact="0.49999999999999999999",
                        judgment="kept")
        audit = RecoveryMetrics()
        with localcontext() as ctx:
            ctx.prec = 4
            ctx.traps[Inexact] = True
            audit.add(NEXT, forecast, decision(NEXT, forecast), decision(NEXT, forecast, ".50", ".50"),
                      view(GAIN, LOSS), None)
            sample = audit.report()["normal"]["original"]
        profit = sample["models"]["refit"]["profit"]
        self.assertEqual((profit["positive_calls"], profit["correct_positive_calls"], profit["precision"]), (1, 1, 1))
        self.assertEqual(sample["models"]["earlier"]["profit"]["positive_calls"], 0)
        self.assertEqual(sample["models"]["refit"]["sale_rise"]["positive_calls"], 1)
        self.assertEqual(sample["refit_minus_earlier"]["profit"]["observed"], -1e-20)
        self.assertEqual(audit.report()["doubled"]["original"]["refit_minus_earlier"]["profit"]["observed"], 1e-20)

    def test_mismatched_inputs_rejected_before_either_cost_is_counted(self):
        audit = RecoveryMetrics()
        first = decision(NEXT)
        for other, source, recovered in (
            (first, view(), gap(GAIN)),
            (first, view(complete=False), None),
            (first, view(complete=False), gap(GAIN, dict(UNKNOWN, win=True))),
            (first, view(GAIN, dict(GAIN, win=False)), None),
            (decision(DAY), view(), None),
            (replace(first, through=NEXT), view(), None),
            (decision(NEXT, dict(FROZEN, profit_prior=.56)), view(), None),
            (replace(first, models=decision(NEXT, profit=".9").models), view(), None),
        ):
            with self.assertRaises(ValueError):
                audit.add(NEXT, FROZEN, first, other, source, recovered)
        self.assertEqual(audit.report()["mature"], 0)
