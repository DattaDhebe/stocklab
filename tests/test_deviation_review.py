"""Fixed historical checks on invented probabilities and funded accounts."""

import json
import unittest
from copy import deepcopy
from datetime import date

from stock_pick_lab.feedback_review import deviation_review

PLAN = tuple(date(year, 2, day) for year in range(2019, 2023) for day in (4, 7))


def _samples(n, *, annual=False):
    samples = {}
    for group, size in (("all", 4), ("annual_positive", 2)):
        sample = {"completed": n * size, "adjusted": n, "unresolved": n, "unfilled": 0, "skipped": 0}
        if not annual:
            sample["deviation_minus_refit"] = {
                "lower_profit_brier": group == "all", "no_higher_sale_rise_brier": group == "all",
                "no_higher_profit_brier": True,
                "profit": {"observed": 0.0, "lower": -.1, "upper": .1},
            }
        samples[group] = sample
    return {"normal": samples}


def _case(cohort, cost):
    days = PLAN[:-2] if cohort == "earlier" else PLAN[-2:]
    account = {"complete": True, "halt": None, "sales": {"completed": 2}}
    return {
        "horizon": "swing", "allocation": "rank", "stop": "standard", "review": "first_close",
        "costs": cost, "cohort": cohort, "first_signal": str(days[0]), "last_signal": str(days[-1]),
        "planned_dates": len(days), "refit": deepcopy(account), "deviation": account,
        "deviation_vs_refit": {"checks": {"positive_net": True, "higher_net": True, "positive_expectancy": True,
                                          "profit_factor_above_1_5": True, "no_higher_drawdown": True}},
    }


def _report():
    comparison = {"main": _samples(2), "follow_up": _samples(1),
                  "by_signal_year": {str(y): _samples(1, annual=True) for y in (2020, 2021, 2022)}}
    data = {"warmup_year": 2019, "main_years": [2020, 2021], "follow_up_year": 2022, "comparison": comparison}
    return {
        "planned_dates": 8, "elapsed_dates": 8, "recorded_dates": 8, "missed_dates": [], "open_dates": [],
        "decision_coverage": {"dates_with_gaps": 0, "gaps": []},
        "swing": {"forecast_deviation": data, "pending": 0, "outside_calendar": 0, "elapsed_recorded_dates": 8},
        "funded": {"notice_input_supplied": True, "split_on": "2022-01-01",
                   "scenarios": [_case("earlier", "normal"), _case("earlier", "doubled"), _case("later", "normal")]},
    }


class DeviationReviewTests(unittest.TestCase):
    def test_twelve_fixed_checks_are_detached_and_diagnostic_only(self):
        report = _report()
        result = deviation_review(report, schedule=PLAN)
        self.assertEqual(result["status"], "met_in_sample")
        self.assertEqual((result["passed"], result["unknown"], result["failed"]), (12, 0, 0))
        self.assertEqual(result["accounts"]["earlier_normal"]["deviation_sales"], 2)
        self.assertFalse(result["automatic_promotion"] or result["trading_authority"] or result["verified_accuracy"])
        self.assertTrue(result["checks"]["main_annual_positive_no_higher_profit_brier"])
        main = result["isolated"]["main"]["all"]
        self.assertEqual(main["completed_by_year"], {"2020": 4, "2021": 4})
        self.assertEqual(main["adjusted_by_year"], {"2020": 1, "2021": 1})
        self.assertEqual(main["unresolved"], 2)
        json.dumps(result, allow_nan=False)
        main["deviation_minus_refit"]["profit"]["upper"] = 1
        result["main_years"].clear()
        self.assertEqual(report, _report())

    def test_exact_normal_cost_flags_on_each_fixed_population(self):
        for period in ("main", "follow_up"):
            for group, key in (("all", "lower_profit_brier"), ("all", "no_higher_sale_rise_brier"),
                               ("annual_positive", "no_higher_profit_brier")):
                report = _report()
                section = report["swing"]["forecast_deviation"]["comparison"][period]
                section["doubled"] = deepcopy(section["normal"])
                delta = section["normal"][group]["deviation_minus_refit"]
                delta[key] = False
                result = deviation_review(report, schedule=PLAN)
                self.assertEqual((result["status"], result["failed"]), ("failed", 1))
                for bad in (None, 1):
                    delta[key] = bad
                    self.assertEqual(deviation_review(report, schedule=PLAN)["unknown"], 1)

    def test_missing_year_or_unadjusted_year_cannot_hide_in_a_pool(self):
        for group in ("all", "annual_positive"):
            for key, value in (("completed", 0), ("completed", True), ("completed", 9), ("adjusted", 0),
                               ("adjusted", -1), ("adjusted", 2), ("adjusted", 1.0)):
                report = _report()
                comp = report["swing"]["forecast_deviation"]["comparison"]
                comp["by_signal_year"]["2021"]["normal"][group][key] = value
                with self.subTest(group=group, field=key, value=value):
                    result = deviation_review(report, schedule=PLAN)
                    self.assertFalse(result["isolated"]["main"][group]["supported"])
                    self.assertEqual(result["status"], "insufficient_evidence")
        report = _report()
        comp = report["swing"]["forecast_deviation"]["comparison"]
        comp["by_signal_year"].pop("2020")
        comp["follow_up"]["normal"]["annual_positive"]["adjusted"] = 0
        self.assertEqual(deviation_review(report, schedule=PLAN)["unknown"], 4)

    def test_frozen_periods_and_coverage_cannot_be_substituted(self):
        for plan in (None, (), PLAN[2:], PLAN[:-2], PLAN[:2] + PLAN[4:], PLAN[:2] + PLAN[1:],
                     PLAN[::-1], (*PLAN, date(2023, 1, 1))):
            with self.subTest(schedule=plan):
                self.assertEqual(deviation_review(_report(), schedule=plan)["status"], "insufficient_evidence")
        report = _report()
        report["swing"]["forecast_deviation"]["main_years"] = [2019, 2021]
        self.assertEqual(deviation_review(report, schedule=PLAN)["status"], "insufficient_evidence")
        report = _report()
        report["swing"]["forecast_deviation"]["signal_dates"] = 7
        self.assertIn("signal_dates_mismatch", deviation_review(report, schedule=PLAN)["blocked_by"])
        for key, value in (("missed_dates", [str(PLAN[1])]), ("open_dates", [str(PLAN[-1])]),
                           ("planned_dates", 9), ("elapsed_dates", 7), ("recorded_dates", 7),
                           ("decision_coverage", {"dates_with_gaps": 1})):
            report = {**_report(), key: value}
            self.assertEqual(deviation_review(report, schedule=PLAN)["status"], "insufficient_evidence", key)
        for key, value in (("pending", 1), ("outside_calendar", 1), ("elapsed_recorded_dates", 7)):
            report = _report()
            report["swing"][key] = value
            self.assertEqual(deviation_review(report, schedule=PLAN)["status"], "insufficient_evidence", key)

    def test_missing_or_mismatched_accounts_never_borrow_feedback_results(self):
        report = _report()
        report.pop("funded")
        self.assertEqual(deviation_review(report, schedule=PLAN)["unknown"], 6)
        for key, value in (("review", "second_close"), ("allocation", "skip"), ("stop", "adverse"),
                           ("first_signal", "2022-02-05"), ("planned_dates", 1), ("horizon", "positional"),
                           ("deviation_vs_refit", None)):
            report = _report()
            case = report["funded"]["scenarios"][2]
            case["feedback_vs_refit"] = case["deviation_vs_refit"]
            case[key] = value
            self.assertIsNone(deviation_review(report, schedule=PLAN)["checks"]["follow_up_positive_net"], key)
        for side in ("refit", "deviation"):
            for change in ({"complete": False}, {"halt": "gap"}, {"sales": {"completed": 0}},
                           {"sales": {"completed": True}}, {"pending_orders": 1}):
                report = _report()
                report["funded"]["scenarios"][1][side].update(change)
                self.assertIsNone(deviation_review(report, schedule=PLAN)["checks"]["doubled_positive_net"])
        report = _report()
        report["funded"]["scenarios"].append(_case("earlier", "normal"))
        self.assertEqual(deviation_review(report, schedule=PLAN)["unknown"], 4)
        for boundary in ("2022-01-99", str(PLAN[-1]), str(PLAN[-3])):
            report = _report()
            report["funded"]["split_on"] = boundary
            self.assertEqual(deviation_review(report, schedule=PLAN)["unknown"], 6)

    def test_observed_failure_remains_visible_during_incomplete_follow_up(self):
        report = _report()
        report["elapsed_dates"] -= 1
        report["funded"]["scenarios"].pop()
        report["funded"]["scenarios"][0]["deviation_vs_refit"]["checks"]["higher_net"] = False
        result = deviation_review(report, schedule=PLAN)
        self.assertEqual((result["status"], result["failed"]), ("failed", 1))
        self.assertIs(result["checks"]["higher_positive_net"], False)
        self.assertGreater(result["unknown"], 0)
