"""Synthetic matched forecast errors and fixed account checks."""

import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.stop_return_metrics import StopSample, stop_review

_DATES = tuple(date(year, 3, 10) for year in range(2016, 2020))


def _record(sample, *values, positive=True, joint=False, active=True, status="completed"):
    sample.add(*(Decimal(v) if v is not None else None for v in values),
               positive=positive, joint=joint, active=active, status=status)


class StopSampleTests(unittest.TestCase):
    def test_three_forecasts_share_sales_with_explicit_fallback_and_missing_counts(self):
        sample = StopSample()
        _record(sample, ".09", ".07", ".05", ".06", joint=True)
        _record(sample, "-.04", "-.04", "-.04", ".01", positive=False, active=False)
        _record(sample, None, None, None, ".12", positive=False, active=False)
        for status in ("unfilled", "skipped", "unresolved"):
            _record(sample, ".01", ".02", ".03", None, status=status)
        groups = sample.report()
        all_rows = groups["all"]
        self.assertEqual(all_rows["raw_statuses"], {"completed": 3, "unfilled": 1, "skipped": 1, "unresolved": 1})
        self.assertEqual([all_rows[k] for k in ("offers", "completed", "adjusted", "abstained",
                                                 "completed_without_model")], [6, 2, 1, 1, 1])
        self.assertEqual(all_rows["actual_mean"], .035)
        self.assertEqual(all_rows["original"]["mse"], .0017)
        self.assertEqual(all_rows["percentage"]["mse"], .0013)
        self.assertEqual(all_rows["corrected"]["mse"], .0013)
        self.assertEqual(all_rows["corrected_minus_original"]["mse"], -.0004)
        self.assertEqual(all_rows["corrected_minus_percentage"], {
            "mse": 0, "mae": 0, "bias": -.01, "lower_mse": False, "no_higher_mse": True})
        self.assertEqual(groups["active"], groups["annual_positive"])
        self.assertEqual(groups["joint_positive"]["offers"], 1)
        json.dumps(groups, allow_nan=False)

    def test_exact_flags_survive_display_ties_and_inactive_groups_never_pass(self):
        sample = StopSample()
        _record(sample, ".02", ".02", ".02", ".01", active=False)
        group = sample.report()["all"]
        self.assertIsNone(group["corrected_minus_percentage"]["no_higher_mse"])
        self.assertIsNone(sample.report()["active"]["percentage"]["mse"])
        with localcontext(prec=4) as context:
            context.traps[Inexact] = True
            _record(sample, ".02" + "0" * 60 + "1", ".019" + "9" * 60, ".02", ".01")
            group = sample.report()["all"]
        self.assertEqual(group["original"], group["percentage"])
        self.assertTrue(group["corrected_minus_original"]["lower_mse"])
        self.assertFalse(group["corrected_minus_percentage"]["no_higher_mse"])

    def test_invalid_triples_are_rejected_atomically(self):
        sample = StopSample()
        for values, kwargs in (
            ((".1", None, ".1", ".1"), {}), ((None, "0", None, "0"), {"active": False, "positive": False}),
            ((".1", ".2", ".1", "0"), {"active": False}), (("1", "NaN", "1", "1"), {}),
            (("0", "0", "0", "-1.1"), {}), (("0", "0", None, "0"), {}),
            (("0", "0", "0", "0"), {"status": "unresolved"}), (("0", "0", "0", "0"), {"active": 1}),
        ):
            with self.subTest(values=values, kwargs=kwargs), self.assertRaises(ValueError):
                _record(sample, *values, **kwargs)
        self.assertEqual(sample.report(), StopSample().report())


def _outcomes(count):
    sample = StopSample()
    for _ in range(count):
        _record(sample, ".04", ".03", ".01", ".02", joint=True)
        _record(sample, "-.02", "-.04", "-.07", "-.07", positive=False)
    return {"normal": sample.report(), "doubled": sample.report()}


def _funded(cohort, costs):
    dates = _DATES[:-1] if cohort == "earlier" else _DATES[-1:]
    case = {"cohort": cohort, "costs": costs, "horizon": "swing", "allocation": "rank",
            "stop": "standard", "review": "first_close", "planned_dates": len(dates),
            "first_signal": str(dates[0]), "last_signal": str(dates[-1])}
    for model in ("spaced", "gross_fit", "stop_fit"):
        case[model] = {"complete": True, "sales": {"completed": 2, "wins": 1, "losses": 1}}
    for model in ("spaced", "gross_fit"):
        case["stop_fit_vs_" + model] = {"checks": dict.fromkeys((
            "higher_net", "positive_net", "no_higher_drawdown", "positive_expectancy", "profit_factor_above_1_5"), True)}
    return case


def _report():
    comparison = {"main": _outcomes(2), "follow_up": _outcomes(1),
                  "by_signal_year": {str(day.year): _outcomes(1) for day in _DATES}}
    data = {"warmup_year": 2016, "main_years": [2017, 2018], "follow_up_year": 2019,
            "signal_dates": 4, "comparison": comparison}
    cases = [_funded("earlier", "normal"), _funded("earlier", "doubled"), _funded("later", "normal")]
    return {"planned_dates": 4, "recorded_dates": 4, "elapsed_dates": 4, "decision_coverage": {"dates_with_gaps": 0},
            "swing": {"stop_correction": data, "elapsed_recorded_dates": 4, "pending": 0},
            "funded": {"notice_input_supplied": True, "split_on": "2019-01-01", "scenarios": cases}}


class StopReviewTests(unittest.TestCase):
    def test_sixteen_checks_require_two_controls_without_promotion(self):
        report = _report()
        result = stop_review(report, schedule=_DATES)
        self.assertEqual((result["status"], result["passed"], result["unknown"]), ("met_in_sample", 16, 0))
        self.assertFalse(result["trading_authority"] or result["verified_accuracy"] or result["automatic_promotion"])
        self.assertEqual(result["accounts"]["earlier_normal"]["stop_fit_sales"], 2)
        group = result["isolated"]["main"]["annual_positive"]
        self.assertEqual(group["adjusted_by_year"], {"2017": 1, "2018": 1})
        self.assertFalse(group["corrected_minus_percentage"]["lower_mse"])
        self.assertTrue(result["checks"]["main_annual_positive_no_higher_mse_vs_percentage"])
        json.dumps(result, allow_nan=False)
        group["corrected_minus_percentage"].clear()
        self.assertEqual(report, _report())

    def test_each_control_votes_separately(self):
        for forecast, account in (("original", "spaced"), ("percentage", "gross_fit")):
            report = _report()
            comparison = report["swing"]["stop_correction"]["comparison"]
            comparison["follow_up"]["normal"]["all"]["corrected_minus_" + forecast]["lower_mse"] = False
            pair = report["funded"]["scenarios"][0]["stop_fit_vs_" + account]["checks"]
            pair.update(higher_net=False, no_higher_drawdown=False)
            result = stop_review(report, schedule=_DATES)
            self.assertEqual({k for k, v in result["checks"].items() if v is False},
                             {"follow_up_lower_mse_vs_" + forecast, "higher_positive_net_vs_" + account,
                              "no_higher_drawdown_vs_" + account})
            self.assertEqual(result["status"], "failed")

    def test_unmatched_counts_and_missing_years_cannot_supply_support(self):
        for key, val in (("adjusted", 0), ("completed", False), ("offers", 3)):
            report = _report()
            annual = report["swing"]["stop_correction"]["comparison"]["by_signal_year"]
            annual["2017"]["normal"]["all"][key] = val
            result = stop_review(report, schedule=_DATES)
            self.assertEqual(result["unknown"], 2)
            self.assertFalse(result["isolated"]["main"]["all"]["supported"])
        report = _report()
        del report["swing"]["stop_correction"]["comparison"]["by_signal_year"]["2019"]
        self.assertEqual(stop_review(report, schedule=_DATES)["unknown"], 4)

    def test_only_original_registered_scenarios_can_score(self):
        for field, val in (("allocation", "skip"), ("first_signal", "2019-02-01"), ("stop_fit_vs_gross_fit", None),
                           ("review", "none"), ("stop", "adverse"), ("planned_dates", True)):
            report = _report()
            report["funded"]["scenarios"][2][field] = val
            result = stop_review(report, schedule=_DATES)
            self.assertIsNone(result["checks"]["follow_up_positive_net"], field)
        report = _report()
        report["funded"]["scenarios"].append(deepcopy(report["funded"]["scenarios"][0]))
        self.assertEqual(stop_review(report, schedule=_DATES)["unknown"], 6)
        report.pop("funded")
        self.assertEqual(stop_review(report, schedule=_DATES)["unknown"], 8)

    def test_settled_cash_is_zero_but_incomplete_cash_is_unknown(self):
        report = _report()
        for case in report["funded"]["scenarios"]:
            case["stop_fit"].update(ending_cash=10000, sales={"completed": 0, "wins": 0, "losses": 0})
            for model in ("spaced", "gross_fit"):
                case["stop_fit_vs_" + model]["checks"].update(positive_net=False, higher_net=False)
        report["funded"]["initial_cash"] = 10000
        result = stop_review(report, schedule=_DATES)
        self.assertEqual((result["failed"], result["unknown"]), (4, 2))
        self.assertIsNone(result["checks"]["positive_expectancy"])
        self.assertIsNone(result["checks"]["profit_factor_above_1_5"])
        report["funded"]["scenarios"][0]["stop_fit"]["complete"] = False
        report["funded"]["scenarios"][1]["gross_fit"]["open_positions"] = 1
        report["funded"]["scenarios"][2]["spaced"]["unresolved"] = 1
        result = stop_review(report, schedule=_DATES)
        self.assertEqual((result["status"], result["unknown"]), ("insufficient_evidence", 8))

    def test_inconsistent_or_missing_shared_checks_do_not_pass(self):
        report = _report()
        main, stress, later = report["funded"]["scenarios"]
        main["stop_fit"]["sales"].update(losses=0, wins=2)
        stress["stop_fit_vs_gross_fit"]["checks"]["positive_net"] = False
        later["stop_fit_vs_spaced"]["checks"]["positive_net"] = 1
        result = stop_review(report, schedule=_DATES)
        for key in ("profit_factor_above_1_5", "doubled_positive_net", "follow_up_positive_net"):
            self.assertIsNone(result["checks"][key])

    def test_display_ties_defer_to_exact_checks_but_contradictions_block_the_pair(self):
        report = _report()
        case = report["funded"]["scenarios"][0]
        for model in ("spaced", "gross_fit", "stop_fit"):
            case[model].update(ending_cash=11200, max_drawdown_pct=1)
        self.assertEqual(stop_review(report, schedule=_DATES)["passed"], 16)
        case["stop_fit"].update(ending_cash=11199, max_drawdown_pct=2)
        result = stop_review(report, schedule=_DATES)
        self.assertEqual(result["accounts"]["earlier_normal"]["reason"], "inconsistent_comparison")
        self.assertEqual(result["unknown"], 6)

    def test_unconfirmed_idle_result_and_missing_notices_supply_no_cash_verdict(self):
        report = _report()
        case = report["funded"]["scenarios"][2]
        case["stop_fit"]["sales"] = {"completed": 0}
        self.assertIsNone(stop_review(report, schedule=_DATES)["checks"]["follow_up_positive_net"])
        report["funded"]["notice_input_supplied"] = False
        self.assertEqual(stop_review(report, schedule=_DATES)["unknown"], 8)

    def test_registration_gaps_withhold_passes_and_preserve_measured_failures(self):
        self.assertEqual(stop_review(_report())["passed"], 0)
        report = _report()
        report["swing"]["pending"] = 1
        report["decision_coverage"]["dates_with_gaps"] = 1
        report["funded"]["scenarios"][0]["stop_fit_vs_spaced"]["checks"]["higher_net"] = False
        result = stop_review(report, schedule=_DATES)
        self.assertEqual((result["unknown"], result["failed"]), (15, 1))
        self.assertEqual(result["blocked_by"], ["pending", "decision_gaps"])
