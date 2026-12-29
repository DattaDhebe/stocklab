"""Independent fictional sales for original and revised horizon summaries."""

import json
import math
import unittest
from decimal import Inexact, localcontext
from itertools import product

from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_model import estimate
from tests.test_horizon_model import fixed, profile, watch


def estimate_pair(p=.7, q=.8):
    return {"profit_probability": p, "sale_rise_probability": q, "profit_prior": .3, "sale_rise_prior": .6}


def sale(cash=15., change=.1, rose=True):
    return {"status": "completed", "reason": "time", "net_pnl": cash, "net_return": change,
            "win": cash > 0, "sale_rise": rose}


class HorizonMetricTests(unittest.TestCase):
    def test_cash_means_count_break_even_losses_and_abstentions_only_on_sales(self):
        rows = [
            (estimate_pair(), sale(15., .1, False), .05),  # distribution funds a gain
            (estimate_pair(), sale(-5., -.01, True), None),  # higher price but costs exceed gain
            (estimate_pair(None, None), sale(0., 0., False), .01),
            (estimate_pair(), {"status": "unfilled"}, .5),
            (estimate_pair(), {"status": "unresolved"}, .8),
        ]
        totals = summarize(iter(rows))
        self.assertTrue(totals["available"])
        self.assertEqual(totals["states"], {"completed": 3, "unfilled": 1, "unresolved": 1, "skipped": 0})
        self.assertEqual((totals["completed"], totals["wins"], totals["losses"], totals["breakeven"]),
                         (3, 1, 1, 1))
        self.assertEqual(totals["sale_rises"], 1)
        self.assertAlmostEqual(totals["net_win_rate_pct"], 100 / 3)
        self.assertEqual(totals["wilson_95_pct"], [6.1492, 79.234])
        self.assertEqual(totals["mean_net_return_pct"], 3)
        self.assertEqual(totals["profit_factor"], 3)
        self.assertAlmostEqual(totals["mean_net_pnl"], 10 / 3)
        self.assertNotIn("max_drawdown_pct", totals)
        self.assertNotIn("net_pnl", totals)
        benchmark = totals["benchmark"]
        self.assertEqual((benchmark["matched"], benchmark["unmatched"], benchmark["outperformed"]), (2, 1, 1))
        self.assertEqual(benchmark["mean_net_return_pct"], 5)
        self.assertEqual(benchmark["mean_benchmark_return_pct"], 3)
        self.assertEqual(benchmark["mean_excess_pp"], 2)
        for key in ("profit_forecast", "sale_rise_forecast"):
            self.assertEqual(totals[key]["abstained"], 1)
            self.assertEqual(totals[key]["scored"], 2)
        json.dumps(totals, allow_nan=False)

    def test_expected_gross_and_prior_use_identical_sales_and_percentage_points(self):
        model = dict(profile(), gross=fixed(.06), gross_prior=.01)
        original = estimate(model, watch())
        original.update({key: model[key] for key in ("sale_rise_prior", "profit_prior", "gross_prior")})
        rows = [
            (original, dict(sale(), gross_return=.02), None),
            (dict(original, expected_gross=-.01, gross_prior=.03),
             dict(sale(-2., -.02), gross_return=.01), .4),
            (dict(original, expected_gross=None), dict(sale(), gross_return=.5), .2),
            (dict(original, gross_prior=None), dict(sale(), gross_return=.5), .2),
            (original, sale(), .2),
            (original, {"status": "unresolved"}, None),
        ]
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            result = summarize(iter(rows))
        gross = result["gross_forecast"]
        self.assertEqual((gross["matched"], gross["unmatched"]), (2, 3))
        self.assertEqual((gross["mean_actual_pct"], gross["mean_expected_pct"], gross["mean_prior_pct"]),
                         (1.5, 2.5, 2))
        self.assertEqual((gross["bias_pp"], gross["prior_bias_pp"]), (1., .5))
        self.assertEqual((gross["mse_pp2"], gross["prior_mse_pp2"]), (10., 2.5))
        self.assertEqual(result["benchmark"]["matched"], 4)
        self.assertEqual(result["profit_forecast"]["scored"], 5)

    def test_controls_bounds_and_conditional_coverage_have_distinct_denominators(self):
        rows = [
            (estimate_pair(.5, .5), sale(9., .03), None),
            (estimate_pair(.6, .1), sale(-4., -.01), None),
            (estimate_pair(None, None), sale(0., 0., False), None),
            (estimate_pair(.4, None), {"status": "unresolved"}, None),
            (estimate_pair(None, .3), {"status": "unresolved"}, None),
            (estimate_pair(.8, None), {"status": "unresolved"}, None),
            (estimate_pair(None, None), {"status": "unresolved"}, None),
            (estimate_pair(), {"status": "skipped"}, None),
            (estimate_pair(), {"status": "unfilled"}, None),
        ]
        result = summarize(rows)
        self.assertEqual(result["completed_or_unresolved"], 7)
        self.assertAlmostEqual(result["conditional_coverage_pct"], 300 / 7)
        self.assertEqual((result["mean_win_pnl"], result["mean_loss_pnl"]), (9., -4.))
        self.assertEqual((result["mean_win_return_pct"], result["mean_loss_return_pct"]), (3., -1.))
        p, q = result["profit_forecast"], result["sale_rise_forecast"]
        self.assertEqual((p["predictions"], p["unresolved_predictions"], p["unresolved_abstentions"]), (4, 2, 2))
        self.assertEqual((q["predictions"], q["unresolved_predictions"], q["unresolved_abstentions"]), (3, 1, 3))
        self.assertEqual((p["scored"], p["abstained"], q["scored"], q["abstained"]), (2, 1, 2, 1))
        self.assertEqual(p["accuracy_bounds_pct"], [25., 75.])
        self.assertEqual(q["accuracy_bounds_pct"], [100 / 3, 200 / 3])
        self.assertEqual(q["prior_accuracy_bounds_pct"], [200 / 3, 100.])
        self.assertEqual(q["always_negative_accuracy_bounds_pct"], [0., 100 / 3])
        self.assertEqual((p["prior_accuracy_pct"], p["always_negative_accuracy_pct"]), (50., 50.))
        self.assertEqual((q["prior_accuracy_pct"], q["always_negative_accuracy_pct"]), (100., 0.))
        self.assertEqual((p["always_negative_brier"], q["always_negative_brier"]), (.5, 1.))
        self.assertEqual((p["prior_brier"], q["prior_brier"]), (.29, .16))
        self.assertEqual((p["unresolved_positive_calls"], q["unresolved_positive_calls"]), (1, 0))
        self.assertEqual((p["paired_advantage_pp"], q["paired_advantage_pp"]), (0., 50.))
        self.assertEqual(p["paired_advantage_bounds_pp"], [-100 / 3, 100 / 3])
        self.assertEqual(q["paired_advantage_bounds_pp"], [100 / 3, 50.])

    def test_paired_bounds_match_all_possible_resolutions_of_up_to_three_unknowns(self):
        # Each possible sale gives the model and the constant call one shared label.
        def difference(calls, outcomes):
            scored = [(call, result) for call, result in zip(calls, outcomes, strict=True) if result is not None]
            if not scored:
                return None
            correct = sum(call == result for call, result in scored)
            negative = sum(not result for _, result in scored)
            return 100 * (correct - negative) / len(scored)

        for known in ((), (True,), (False,), (True, False), (True,) * 3, (False,) * 3):
            settled = [(estimate_pair(.5, .5), sale(1, .01, False) if win else sale(-1, -.01, True), None)
                       for win in known]
            for size in range(4):
                for positives in range(size + 1):
                    pending = [estimate_pair(.8, .1) if i < positives else estimate_pair(.1, .8)
                               for i in range(size)]
                    report = summarize(settled + [(p, {"status": "unresolved"}, None) for p in pending])
                    for target in ("profit", "sale_rise"):
                        with self.subTest(known=known, size=size, positives=positives, target=target):
                            scores = report[target + "_forecast"]
                            labels = tuple(win if target == "profit" else not win for win in known)
                            observed = (True,) * len(known)
                            extra = tuple(p[target + "_probability"] >= .5 for p in pending)
                            possible = {difference(observed + extra, labels + outcomes)
                                        for outcomes in product((None, False, True), repeat=size)}
                            possible.discard(None)
                            bounds = [min(possible), max(possible)] if possible else None
                            self.assertEqual(scores["unresolved_positive_calls"], sum(extra))
                            self.assertEqual(scores["paired_advantage_pp"], difference(observed, labels))
                            self.assertEqual(scores["paired_advantage_bounds_pp"], bounds)

    def test_unknown_only_predictions_have_bounds_and_no_observed_accuracy(self):
        result = summarize([(estimate_pair(.4, None), {"status": "unresolved"}, None)])
        self.assertEqual(result["conditional_coverage_pct"], 0.)
        self.assertEqual(result["profit_forecast"]["accuracy_bounds_pct"], [0., 100.])
        self.assertIsNone(result["sale_rise_forecast"]["accuracy_bounds_pct"])
        self.assertEqual(result["profit_forecast"]["paired_advantage_bounds_pp"], [0., 0.])
        self.assertIsNone(result["sale_rise_forecast"]["paired_advantage_bounds_pp"])
        for target in ("profit_forecast", "sale_rise_forecast"):
            for key in ("accuracy_pct", "prior_accuracy_pct", "always_negative_accuracy_pct",
                        "brier", "prior_brier", "always_negative_brier", "paired_advantage_pp"):
                self.assertIsNone(result[target][key])
        self.assertIsNone(summarize([])["conditional_coverage_pct"])
        for key in ("mean_win_pnl", "mean_loss_pnl", "mean_win_return_pct", "mean_loss_return_pct"):
            self.assertIsNone(result[key])
        gross = summarize([(estimate_pair(), sale(), .1)])["gross_forecast"]
        self.assertEqual((gross["matched"], gross["unmatched"]), (0, 1))
        for key in ("mean_actual_pct", "mean_expected_pct", "mean_prior_pct",
                    "bias_pp", "prior_bias_pp", "mse_pp2", "prior_mse_pp2"):
            self.assertIsNone(gross[key])

    def test_invalid_gross_data_never_becomes_an_error_score(self):
        for key in ("expected_gross", "gross_prior", "gross_return"):
            for value in (math.nan, math.inf, False, -1.1):
                forecast = dict(estimate_pair(), expected_gross=.1, gross_prior=.01)
                actual = dict(sale(), gross_return=.12)
                (actual if key == "gross_return" else forecast)[key] = value
                with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                    summarize([(forecast, actual, None)])

    def test_priors_and_positive_calls_use_each_targets_paired_sales_only(self):
        totals = summarize([
            (estimate_pair(.8, .3), sale(8., .08, False), None),
            (estimate_pair(.5, .6), sale(-2., -.02, True), None),
            (estimate_pair(None, .2), sale(-3., -.03, False), None),
            (estimate_pair(.1, None), sale(0., 0., False), None),
        ])
        p = totals["profit_forecast"]
        self.assertEqual((p["scored"], p["abstained"], p["correct"], p["actual_positives"]), (3, 1, 2, 1))
        self.assertEqual((p["positive_calls"], p["correct_positive_calls"]), (2, 1))
        self.assertEqual((p["precision"], p["recall"]), (.5, 1))
        self.assertAlmostEqual(p["accuracy_pct"], 200 / 3)
        self.assertAlmostEqual(p["brier"], (.04 + .25 + .01) / 3)
        self.assertAlmostEqual(p["prior_brier"], (.49 + .09 + .09) / 3)
        self.assertEqual((p["prior_correct"], p["always_negative_correct"]), (2, 2))
        q = totals["sale_rise_forecast"]
        self.assertEqual((q["scored"], q["abstained"], q["correct"], q["actual_positives"]), (3, 1, 3, 1))
        self.assertEqual((q["positive_calls"], q["correct_positive_calls"]), (1, 1))
        self.assertAlmostEqual(q["brier"], (.09 + .16 + .04) / 3)
        self.assertAlmostEqual(q["prior_brier"], (.36 + .16 + .36) / 3)
        self.assertEqual((q["prior_correct"], q["always_negative_correct"]), (1, 2))
        self.assertEqual(totals["benchmark"]["matched"], 0)
        self.assertIsNone(totals["benchmark"]["mean_excess_pp"])

    def test_exact_half_threshold_survives_display_rounding_and_host_context(self):
        model = dict(profile(), profit=fixed(.5), sale_rise=fixed(math.nextafter(.5, 0)), sale_rise_weight=.4)
        prediction = estimate(model, watch())
        prediction.update(profit_prior=model["profit_prior"], sale_rise_prior=model["sale_rise_prior"])
        self.assertEqual(prediction["profit_probability"], prediction["sale_rise_probability"])
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            totals = summarize([(prediction, sale(1e-19, 1e-21, False), 0.)])
            missing = summarize([(prediction, {"status": "unresolved"}, None)])
        self.assertEqual(missing["profit_forecast"]["unresolved_positive_calls"], 1)
        self.assertEqual(missing["sale_rise_forecast"]["unresolved_positive_calls"], 0)
        self.assertEqual(missing["profit_forecast"]["paired_advantage_bounds_pp"], [-100., 100.])
        self.assertEqual(missing["sale_rise_forecast"]["paired_advantage_bounds_pp"], [0., 0.])
        self.assertEqual(totals["profit_forecast"]["correct"], 1)
        self.assertEqual(totals["sale_rise_forecast"]["correct"], 1)
        self.assertEqual(totals["profit_forecast"]["positive_calls"], 1)
        self.assertEqual(totals["sale_rise_forecast"]["positive_calls"], 0)
        self.assertEqual(totals["wins"], 1)
        self.assertIsNone(totals["profit_factor"])
        self.assertGreater(totals["benchmark"]["mean_excess_pp"], 0)

    def test_empty_non_sales_and_fully_abstained_cohorts_keep_denominators(self):
        for rows in ([], [(estimate_pair(), {"status": "skipped"}, 0.)]):
            totals = summarize(rows)
            self.assertFalse(totals["available"])
            self.assertEqual(sum(totals["states"].values()), len(rows))
            self.assertEqual(totals["completed"], 0)
            for key in ("mean_net_pnl", "net_win_rate_pct", "wilson_95_pct", "mean_net_return_pct", "profit_factor"):
                self.assertIsNone(totals[key])
        totals = summarize([(estimate_pair(None, None), sale(-1, -.01, False), None)])
        self.assertEqual(totals["net_win_rate_pct"], 0.)
        self.assertEqual(totals["profit_factor"], 0.)
        for key in ("profit_forecast", "sale_rise_forecast"):
            forecast = totals[key]
            self.assertEqual((forecast["scored"], forecast["abstained"]), (0, 1))
            for name in ("accuracy_pct", "precision", "recall", "brier", "prior_brier"):
                self.assertIsNone(forecast[name])

    def test_every_outcome_checks_the_forecast_even_without_an_entry(self):
        for status in ("skipped", "unfilled", "unresolved", "completed"):
            outcome = sale() if status == "completed" else {"status": status}
            for key in ("profit", "sale_rise"):
                probability = key + "_probability"
                prior = key + "_prior"
                for change in ({probability: False}, {probability: math.nan}, {probability: 1.2},
                               {probability + "_exact": "0.9"}, {probability: None, probability + "_exact": "0.4"},
                               {prior: -1}, {prior: None}, {probability: None, prior: math.inf}):
                    with self.subTest(status=status, change=change), self.assertRaises(ValueError):
                        summarize([(estimate_pair(), sale(), None), (estimate_pair() | change, outcome, None)])

    def test_incomplete_sale_must_still_match_the_offer(self):
        terms = {"ticker": "XNAS:007", "issuer": "seven", "signal_date": "2025-01-03", "rank": 1}
        for status in ("skipped", "unfilled", "unresolved"):
            for mismatch in ({"ticker": "XLON:007"}, {"issuer": "other"}, {"signal_date": "2025-01-02"},
                             {"rank": 2}, {"rank": True}):
                with self.subTest(status=status, mismatch=mismatch), self.assertRaises(ValueError):
                    summarize([(terms | estimate_pair(), dict(terms | mismatch, status=status), None)])

    def test_non_entries_leave_probability_and_profit_denominators_unchanged(self):
        completed = (estimate_pair(), sale(4., .02, False), None)
        control = summarize([completed])
        for forecast in ({}, estimate_pair(None, None), estimate_pair(0., 1.)):
            result = summarize([completed, (forecast, {"status": "unfilled"}, None),
                                (forecast, {"status": "skipped"}, None)])
            self.assertEqual(result.pop("states"), {"completed": 1, "unresolved": 0, "unfilled": 1, "skipped": 1})
            self.assertEqual(result, {k: v for k, v in control.items() if k != "states"})

    def test_contradictory_or_nonfinite_inputs_do_not_enter_a_summary(self):
        for invalid in (dict(sale(), win=False), dict(sale(), sale_rise=1), dict(sale(), status="unresolved"),
                        dict(sale(), status="pending"), dict(sale(), net_return=-.1),
                        dict(sale(), net_pnl=math.nan), dict(sale(), net_return=math.inf)):
            with self.subTest(sale=invalid), self.assertRaises(ValueError):
                summarize([(estimate_pair(), invalid, 0.)])
        for bad in (dict(estimate_pair(), profit_probability_exact="NaN"), estimate_pair(True, .5),
                    estimate_pair(2, .2), dict(estimate_pair(), profit_probability_exact="0.8"),
                    dict(estimate_pair(), sale_rise_prior=-.1)):
            with self.subTest(forecast=bad), self.assertRaises(ValueError):
                summarize([(bad, sale(), 0.)])
        for bad in (math.nan, math.inf, False):
            with self.subTest(benchmark=bad), self.assertRaises(ValueError):
                summarize([(estimate_pair(), sale(), bad)])
