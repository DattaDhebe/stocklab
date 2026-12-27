"""Predeclared checks on fictional accounts with irregular planned exchange dates."""

import json
from copy import deepcopy
from datetime import date, datetime
from itertools import product
from unittest import TestCase

from stock_pick_lab.opening_review import review_opening

PLAN = (date(2018, 1, 3), date(2018, 12, 28), date(2019, 1, 4), date(2019, 12, 30),
        date(2020, 1, 8), date(2020, 12, 29), date(2021, 1, 6), date(2021, 3, 4))


def scenario(cohort="earlier", costs="normal", horizon="swing", stop="standard", review="first_close"):
    days = PLAN[:-2] if cohort == "earlier" else PLAN[-2:]
    checks = {"positive_net": True, "higher_net": True, "positive_expectancy": True,
              "profit_factor_above_1_5": True, "no_higher_drawdown": True, "no_lower_rise_rate": True}
    # Display amounts deliberately tie. Only the original exact flags can resolve these comparisons.
    account = {"complete": True, "halt": None, "ending_cash": 100001.0, "max_drawdown_pct": 1.0,
               "sales": {"completed": 6, "sale_rises": 4, "losses": 1, "profit_factor": 1.5}}
    capped = dict(account, sales=dict(account["sales"], completed=3, sale_rises=2))
    return {"cohort": cohort, "costs": costs, "horizon": horizon, "allocation": "rank",
            "stop": stop, "review": review, "complete": False,  # The unrelated control pair may have halted.
            "first_signal": str(days[0]), "last_signal": str(days[-1]), "planned_dates": len(days),
            "refit": account, "capped": capped, "capped_vs_refit": {"checks": checks}}


def report():
    return {"funded": {"notice_input_supplied": True, "split_on": "2021-01-01",
                       "scenarios": [scenario(), scenario(costs="doubled"), scenario(cohort="later")]}}


class OpeningReviewTests(TestCase):
    def test_exact_primary_checks_and_no_secondary_substitution(self):
        source = report()
        before = deepcopy(source)
        review = review_opening(source, schedule=PLAN)
        self.assertEqual(source, before)
        self.assertEqual((review["passed"], review["unknown"], review["failed"]), (8, 0, 0))
        self.assertEqual(review["status"], "met_in_sample")
        self.assertEqual(review["positional"]["unknown"], 8)
        self.assertTrue(review["checks"]["normal_no_lower_rise_rate"])  # 2/3 equals 4/6
        self.assertTrue(review["checks"]["normal_profit_factor_above_1_5"])
        self.assertFalse(review["verified_accuracy"] or review["automatic_promotion"] or review["trading_authority"])
        json.dumps(review, allow_nan=False)

    def test_grid_does_not_rescue_a_failed_primary_with_any_alternative(self):
        data = report()
        cases = [scenario(*terms) for terms in product(("earlier", "later"), ("normal", "doubled"),
                 ("swing", "positional"), ("standard", "adverse"), ("first_close", "second_close"))]
        cases[0]["capped_vs_refit"]["checks"]["higher_net"] = False
        data["funded"]["scenarios"] = cases + [dict(scenario(), allocation="skip")]
        review = review_opening(data, schedule=PLAN)
        self.assertEqual((review["status"], review["failed"]), ("failed", 1))
        self.assertEqual(review["positional"]["status"], "met_in_sample")
        self.assertEqual(review["rank_cases"]["supplied"], 32)
        self.assertFalse(review["checks"]["normal_higher_positive_net"])

    def test_only_the_registered_dates_define_the_boundary(self):
        source = report()
        for boundary in ("2020-12-30", "2021-01-01", "2021-01-06"):
            source["funded"]["split_on"] = boundary
            self.assertEqual(review_opening(source, schedule=PLAN)["passed"], 8)
        for boundary in (None, "2020-12-29", "2021-01-07", "2021-01-99", "20210101"):
            source["funded"]["split_on"] = boundary
            self.assertEqual(review_opening(source, schedule=PLAN)["unknown"], 8)
        for plan in (None, (), PLAN[2:], PLAN[:-2], PLAN[:2] + PLAN[4:], PLAN[:2] + PLAN[1:],
                     PLAN[:2] + tuple(reversed(PLAN[2:])), (*PLAN, date(2022, 1, 4)),
                     (datetime(2018, 1, 3), *PLAN[1:])):
            with self.subTest(plan=plan):
                self.assertEqual(review_opening(report(), schedule=plan)["unknown"], 8)

    def test_case_identity_endpoint_and_missing_or_duplicate_account(self):
        for field, value in (("review", "none"), ("allocation", "optimize"), ("horizon", "positional"),
                             ("stop", "adverse"), ("first_signal", "2021-01-07"), ("last_signal", "2021-03-05"),
                             ("planned_dates", 3), ("capped_vs_refit", None)):
            data = report()
            data["funded"]["scenarios"][2][field] = value
            result = review_opening(data, schedule=PLAN)
            self.assertIsNone(result["checks"]["follow_up_positive_net"], field)
            self.assertEqual(result["status"], "insufficient_evidence")
        source = report()
        source["funded"]["scenarios"].append(scenario())
        self.assertEqual(review_opening(source, schedule=PLAN)["unknown"], 5)
        source["funded"]["notice_input_supplied"] = False
        self.assertEqual(review_opening(source, schedule=PLAN)["unknown"], 8)
        self.assertEqual(review_opening({}, schedule=PLAN)["unknown"], 8)

    def test_complete_no_sale_cannot_pass_positive_cash_or_supply_a_rate(self):
        for index in (0, 2):
            data = report()
            case = data["funded"]["scenarios"][index]
            case["capped"]["sales"].update(completed=0, sale_rises=0, losses=0)
            case["capped"]["ending_cash"] = 100000.0
            case["capped_vs_refit"]["checks"].update(positive_net=False, higher_net=False,
                                                      no_lower_rise_rate=None, positive_expectancy=None,
                                                      profit_factor_above_1_5=None)
            review = review_opening(data, schedule=PLAN)
            self.assertEqual((review["status"], review["failed"]), ("failed", 1))
            self.assertEqual(review["unknown"], 3 if index == 0 else 0)
            case["capped"]["complete"] = False
            self.assertEqual(review_opening(data, schedule=PLAN)["status"], "insufficient_evidence")

    def test_integer_direction_counts_and_unrounded_flags_must_agree(self):
        data = report()
        first = data["funded"]["scenarios"][0]
        first["capped"]["sales"]["sale_rises"] = 1
        checks = first["capped_vs_refit"]["checks"]
        self.assertIsNone(review_opening(data, schedule=PLAN)["checks"]["normal_no_lower_rise_rate"])
        checks["no_lower_rise_rate"] = False
        checks["positive_expectancy"] = 1
        checks["profit_factor_above_1_5"] = False
        measured = review_opening(data, schedule=PLAN)
        self.assertEqual((measured["failed"], measured["unknown"]), (2, 1))
        first["capped"]["sales"]["sale_rises"] = True
        self.assertIsNone(review_opening(data, schedule=PLAN)["checks"]["normal_no_lower_rise_rate"])
        first["capped"]["sales"]["losses"] = 0
        self.assertIsNone(review_opening(data, schedule=PLAN)["checks"]["normal_profit_factor_above_1_5"])

    def test_halted_comparisons_and_incomplete_measures_are_unknown(self):
        for field, value in (("complete", 1), ("complete", False), ("halt", {"reason": "unknown"}),
                             ("unresolved", 1), ("pending_orders", 1), ("open_positions", 1)):
            source = report()
            case = source["funded"]["scenarios"][1]
            case["refit"][field] = value
            case["capped_vs_refit"]["checks"]["higher_net"] = False
            result = review_opening(source, schedule=PLAN)
            self.assertEqual((result["failed"], result["unknown"]), (0, 2), field)
        source = report()
        source["funded"]["scenarios"][1]["capped_vs_refit"]["checks"].pop("higher_net")
        self.assertEqual(review_opening(source, schedule=PLAN)["unknown"], 1)

    def test_complete_zero_net_already_fails_the_combined_requirement(self):
        data = report()
        case = data["funded"]["scenarios"][1]
        case["capped"]["sales"].update(completed=0, sale_rises=0, losses=0)
        case["capped_vs_refit"]["checks"].update(positive_net=False, higher_net=None)
        result = review_opening(data, schedule=PLAN)
        self.assertIs(result["checks"]["doubled_higher_positive_net"], False)
        self.assertEqual(result["status"], "failed")

    def test_missing_account_inputs_are_never_interpreted_as_confirmed(self):
        for data in ({"funded": None}, {"funded": {"scenarios": None}}, {"funded": {"scenarios": [None]}}):
            self.assertEqual(review_opening(data, schedule=PLAN)["unknown"], 8)

    def test_stale_unrounded_flags_cannot_override_strictly_ordered_display_values(self):
        for key, value in (("ending_cash", 90000), ("max_drawdown_pct", 90), ("profit_factor", .1),
                           ("net_pnl", -1), ("mean_net_pnl", -1), ("reserved", 0), ("wins", 3)):
            source = report()
            source["funded"]["initial_cash"] = 100000
            capped = source["funded"]["scenarios"][0]["capped"]
            target = capped if key in ("ending_cash", "max_drawdown_pct", "reserved") else capped["sales"]
            target[key] = value
            result = review_opening(source, schedule=PLAN)
            self.assertEqual(result["status"], "insufficient_evidence", key)
            self.assertEqual(result["failed"], 0)

    def test_display_ties_preserve_exact_checks_and_false_flags_also_need_consistent_direction(self):
        source = report()
        source["funded"]["initial_cash"] = 100001.0
        case = source["funded"]["scenarios"][0]
        case["capped"].update(reserved=4, unfilled=1)
        self.assertEqual(review_opening(source, schedule=PLAN)["passed"], 8)
        case["capped_vs_refit"]["checks"]["higher_net"] = False
        self.assertEqual(review_opening(source, schedule=PLAN)["failed"], 1)
        case["capped"]["ending_cash"] = 100002.0
        self.assertEqual(review_opening(source, schedule=PLAN)["status"], "insufficient_evidence")
