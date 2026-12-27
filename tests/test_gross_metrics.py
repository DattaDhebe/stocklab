"""Synthetic paired return forecasts and frozen swing comparisons."""

import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.gross_metrics import GrossSample, gross_review

_PLAN = tuple(date(year, 2, day) for year in range(2019, 2023) for day in (3, 4))


def _add(sample, before, after, actual, *, positive=False, joint=False, active=True, status="completed"):
    args = [Decimal(x) if x is not None else None for x in (before, after, actual)]
    sample.add(*args, positive=positive, joint=joint, active=active, status=status)


class GrossSampleTests(unittest.TestCase):
    def test_matched_return_errors_include_inactive_pairs_and_exclude_abstentions_and_misses(self):
        sample = GrossSample()
        _add(sample, ".05", ".03", ".02", positive=True, joint=True)
        _add(sample, "-.01", "-.01", ".01", active=False)
        _add(sample, None, None, ".8", active=False)
        _add(sample, None, None, None, active=False, status="unfilled")
        for state in ("unfilled", "skipped", "unresolved"):
            _add(sample, ".9", ".1", None, positive=True, status=state)
        report = sample.report()
        group = report["all"]
        self.assertEqual(group["raw_statuses"], {"completed": 3, "unfilled": 2, "skipped": 1, "unresolved": 1})
        self.assertEqual((group["offers"], group["abstained"], group["completed_without_model"]), (7, 2, 1))
        self.assertEqual((group["completed"], group["adjusted"]), (2, 1))
        self.assertEqual((group["unfilled"], group["unresolved"], group["skipped"]), (1, 1, 1))
        self.assertEqual(group["actual_mean"], .015)
        self.assertEqual(group["original"], {"mean": .02, "mse": .00065, "mae": .025, "bias": .005})
        self.assertEqual(group["corrected"], {"mean": .01, "mse": .00025, "mae": .015, "bias": -.005})
        difference = group["corrected_minus_original"]
        self.assertEqual((difference["mse"], difference["mae"], difference["bias"]), (-.0004, -.01, -.01))
        self.assertIs(difference["lower_mse"], True)
        self.assertEqual(report["annual_positive"]["offers"], 4)
        self.assertEqual(report["joint_positive"]["offers"], 1)
        self.assertEqual(report["active"]["completed"], 1)
        self.assertEqual(report["active"]["corrected"]["mae"], .01)
        report["active"]["corrected"]["mae"] = 100
        self.assertEqual(sample.report()["active"]["corrected"]["mae"], .01)
        json.dumps(sample.report(), allow_nan=False)

    def test_mse_flags_preserve_exact_order_even_when_display_is_tied(self):
        for end, lower, no_higher in (("4", True, True), ("5", False, True), ("6", False, False)):
            with self.subTest(last_digit=end), localcontext() as context:
                context.prec = 5
                context.traps[Inexact] = True
                sample = GrossSample()
                prefix = ".01" + "0" * 1297
                _add(sample, prefix + "5", prefix + end, "0", positive=True)
                result = sample.report()["all"]
                self.assertEqual(result["original"]["mse"], result["corrected"]["mse"])
                self.assertIs(result["corrected_minus_original"]["lower_mse"], lower)
                self.assertIs(result["corrected_minus_original"]["no_higher_mse"], no_higher)

    def test_independent_fraction_oracle_for_both_signs_and_unchanged_observations(self):
        sample = GrossSample()
        rows = [(".1", ".2", "-.08"), ("-.22", ".02", "0"), ("0", "0", "-1"),
                ("-.0001", "-.0002", ".008"), (".3333333333333333333", ".3", "1.1")]
        for row in rows:
            _add(sample, *row, active=row[0] != row[1])
        for i, model in enumerate(("original", "corrected")):
            errors = [Fraction(row[i]) - Fraction(row[2]) for row in rows]
            group = sample.report()["all"][model]
            self.assertEqual(group["mse"], float(sum(x**2 for x in errors) / len(rows)))
            self.assertEqual(group["mae"], float(sum(abs(x) for x in errors) / len(rows)))
            self.assertEqual(group["bias"], float(sum(errors) / len(rows)))

    def test_inactive_or_no_completed_pairs_do_not_earn_an_error_comparison(self):
        sample = GrossSample()
        _add(sample, None, None, "0", active=False)
        _add(sample, ".1", ".2", None, status="unresolved", positive=True)
        for group in sample.report().values():
            self.assertIsNone(group["actual_mean"])
            self.assertTrue(all(v is None for v in group["original"].values()))
            self.assertTrue(all(v is None for v in group["corrected_minus_original"].values()))
        _add(sample, "0", "0", "0", active=False)
        group = sample.report()["all"]
        self.assertEqual(group["original"]["mse"], 0)
        self.assertIsNone(group["corrected_minus_original"]["no_higher_mse"])

    def test_invalid_values_are_rejected_before_any_counter_changes(self):
        sample = GrossSample()
        base = {"original": Decimal(".04"), "corrected": Decimal(".03"), "actual": Decimal(".01"),
                "positive": True, "joint": True, "active": True, "status": "completed"}
        for invalid in ({"original": None}, {"corrected": None}, {"actual": None}, {"actual": Decimal("-1.1")},
                        {"original": .1}, {"corrected": Decimal("NaN")}, {"actual": Decimal("Infinity")},
                        {"actual": Decimal("1e-1301")}, {"active": 1}, {"positive": False}, {"joint": 1},
                        {"active": False}, {"status": "skipped"}, {"status": "unresolved"},
                        {"status": "pending", "actual": None}, {"original": None, "corrected": None}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sample.add(**{**base, **invalid})
        self.assertEqual(sample.report(), GrossSample().report())


def _sample(n, active=True):
    sample = GrossSample()
    for _ in range(n):
        _add(sample, ".04", ".02" if active else ".04", ".01", positive=True, joint=True, active=active)
        _add(sample, "-.08", "-.07" if active else "-.08", "-.05", active=active)
        _add(sample, ".01", ".01", None, active=False, status="skipped")
    return {"normal": sample.report(), "doubled": sample.report()}


def _case(cohort, costs):
    dates = _PLAN[:-2] if cohort == "earlier" else _PLAN[-2:]
    book = {"complete": True, "halt": None, "sales": {"completed": 2, "wins": 1, "losses": 1}}
    return {
        "cohort": cohort, "costs": costs, "horizon": "swing", "stop": "standard", "review": "first_close",
        "allocation": "rank", "planned_dates": len(dates), "first_signal": str(dates[0]), "last_signal": str(dates[-1]),
        "spaced": deepcopy(book), "gross_fit": book,
        "gross_fit_vs_spaced": {"checks": {"higher_net": True, "positive_net": True, "no_higher_drawdown": True,
                                          "positive_expectancy": True, "profit_factor_above_1_5": True}},
    }


def _report():
    comparison = {"overall": _sample(4), "main": _sample(2), "follow_up": _sample(1),
                  "by_signal_year": {str(y): _sample(1) for y in range(2019, 2023)}}
    data = {"warmup_year": 2019, "main_years": [2020, 2021], "follow_up_year": 2022,
            "comparison": comparison, "signal_dates": 8}
    return {
        "planned_dates": 8, "recorded_dates": 8, "elapsed_dates": 8, "missed_dates": [], "open_dates": [],
        "decision_coverage": {"dates_with_gaps": 0},
        "swing": {"gross_correction": data, "pending": 0, "outside_calendar": 0, "elapsed_recorded_dates": 8},
        "funded": {"notice_input_supplied": True, "split_on": "2022-01-01",
                   "scenarios": [_case("earlier", "normal"), _case("earlier", "doubled"), _case("later", "normal")]},
    }


class GrossReviewTests(unittest.TestCase):
    def test_fixed_ten_checks_are_descriptive_and_detached(self):
        report = _report()
        result = gross_review(report, schedule=_PLAN)
        self.assertEqual((result["status"], result["passed"], result["unknown"]), ("met_in_sample", 10, 0))
        self.assertFalse(result["automatic_promotion"] or result["trading_authority"] or result["verified_accuracy"])
        self.assertEqual(result["accounts"]["earlier_normal"]["spaced_sales"], 2)
        self.assertEqual(result["accounts"]["earlier_normal"]["gross_fit_sales"], 2)
        annual = result["isolated"]["main"]["annual_positive"]
        self.assertEqual(annual["adjusted_by_year"], {"2020": 1, "2021": 1})
        self.assertTrue(annual["supported"])
        json.dumps(result, allow_nan=False)
        annual["corrected_minus_original"].clear()
        result["main_years"].clear()
        self.assertEqual(report, _report())

    def test_exact_normal_cost_flags_strict_on_all_but_a_tie_is_allowed_on_annual_positives(self):
        for period in ("main", "follow_up"):
            for group, flag, key in (("all", "lower_mse", "lower_mse"),
                                     ("annual_positive", "no_higher_mse", "annual_positive_no_higher_mse")):
                report = _report()
                sample = report["swing"]["gross_correction"]["comparison"][period]["normal"][group]
                sample["corrected_minus_original"][flag] = False
                result = gross_review(report, schedule=_PLAN)
                self.assertEqual(result["failed"], 1)
                self.assertIs(result["checks"][period + "_" + key], False)
                sample["corrected_minus_original"][flag] = 1
                self.assertEqual(gross_review(report, schedule=_PLAN)["unknown"], 1)

    def test_each_scored_year_needs_active_completed_pairs_and_matching_coverage(self):
        for key, value in (("adjusted", 0), ("adjusted", True), ("completed", 0),
                           ("unresolved", 1), ("unfilled", -1), ("skipped", 2), ("abstained", 1)):
            report = _report()
            years = report["swing"]["gross_correction"]["comparison"]["by_signal_year"]
            years["2021"]["normal"]["all"][key] = value
            result = gross_review(report, schedule=_PLAN)
            self.assertFalse(result["isolated"]["main"]["all"]["supported"], key)
            self.assertEqual(result["status"], "insufficient_evidence")
        report = _report()
        del report["swing"]["gross_correction"]["comparison"]["by_signal_year"]["2022"]
        self.assertEqual(gross_review(report, schedule=_PLAN)["unknown"], 2)

    def test_missing_or_unsupported_accounts_never_borrow_another_pair(self):
        report = _report()
        report.pop("funded")
        self.assertEqual(gross_review(report, schedule=_PLAN)["unknown"], 6)
        for key, value in (("allocation", "skip"), ("review", "none"), ("stop", "adverse"),
                           ("horizon", "positional"), ("planned_dates", 1), ("first_signal", "2022-01-27"),
                           ("last_signal", "2022-03-01"), ("gross_fit_vs_spaced", None)):
            report = _report()
            case = report["funded"]["scenarios"][2]
            case["spaced_vs_refit"] = case["gross_fit_vs_spaced"]
            case[key] = value
            self.assertIsNone(gross_review(report, schedule=_PLAN)["checks"]["follow_up_positive_net"], key)
        for side in ("spaced", "gross_fit"):
            for update in ({"complete": False}, {"halt": "gap"}, {"sales": {"completed": True}},
                           {"sales": {"completed": 0}}, {"open_positions": 1}, {"pending_orders": 1}):
                report = _report()
                report["funded"]["scenarios"][1][side].update(update)
                self.assertIsNone(gross_review(report, schedule=_PLAN)["checks"]["doubled_positive_net"])
        report = _report()
        report["funded"]["scenarios"].append(_case("earlier", "normal"))
        self.assertEqual(gross_review(report, schedule=_PLAN)["unknown"], 4)
        for change in ({"notice_input_supplied": False}, {"split_on": "2022-13-01"}, {"split_on": "2021-01-01"}):
            report = _report()
            report["funded"].update(change)
            self.assertEqual(gross_review(report, schedule=_PLAN)["unknown"], 6)

    def test_incomplete_schedule_withholds_passes_without_erasing_a_measured_failure(self):
        for schedule in (None, _PLAN[:-2], _PLAN[::-1], _PLAN[2:]):
            self.assertEqual(gross_review(_report(), schedule=schedule)["status"], "insufficient_evidence")
        for change in ({"open_dates": [str(_PLAN[-1])]}, {"missed_dates": [str(_PLAN[0])]},
                       {"elapsed_dates": 7}, {"decision_coverage": {"dates_with_gaps": 1}}):
            report = _report()
            report.update(change)
            report["funded"]["scenarios"][0]["gross_fit_vs_spaced"]["checks"]["higher_net"] = False
            result = gross_review(report, schedule=_PLAN)
            self.assertIs(result["checks"]["higher_positive_net"], False)
            self.assertEqual((result["status"], result["failed"], result["unknown"]), ("failed", 1, 9))
        for key in ("pending", "outside_calendar"):
            report = _report()
            report["swing"][key] = 1
            self.assertEqual(gross_review(report, schedule=_PLAN)["status"], "insufficient_evidence")
