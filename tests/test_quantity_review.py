"""The historical order comparison must withhold unsupported forecasts and unsettled cash."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.quantity_picks import QuantityIndex
from stock_pick_lab.quantity_review import review_quantity


def _period(n):
    return {"completed": n, "scored": n, "unsupported": 0, "lower_brier": True, "no_higher_brier": True,
            "brier": {"refit": 0.21, "quantity": 0.20, "prior": 0.25}}


def _case(cohort, costs):
    early = cohort == "earlier"
    years = [2020, 2021, 2022] if early else [2023]
    account = {"complete": True, "halt": None, "sales": {"completed": len(years)}, "reasons": {}}
    return {
        "cohort": cohort, "costs": costs, "horizon": "swing", "allocation": "rank", "stop": "standard",
        "review": "first_close", "first_signal": str(years[0]) + "-01-06", "last_signal": str(years[-1]) + "-10-07",
        "refit": deepcopy(account), "quantity": account, "quantity_vs_refit": {"checks": {
            "higher_net": True, "positive_net": True, "at_least_control_net": True, "positive_expectancy": True,
            "profit_factor_above_1_5": True, "no_higher_drawdown": True}},
        "quantity_audit": {"refit": {"all": _period(len(years)), "main": _period(2),
                                     "by_signal_year": {str(y): _period(1) for y in years}}},
    }


def _report():
    return {"quantity_model": {"warmup_year": 2020}, "funded": {
        "split_on": "2023-01-01", "notice_input_supplied": True,
        "scenarios": [_case("earlier", "normal"), _case("earlier", "doubled"), _case("later", "normal")]}}


class QuantityReviewTests(unittest.TestCase):
    def test_partial_split_cannot_award_or_fail_full_period_checks(self):
        for split in ("2022-06-01", "2023-06-01"):
            report = _report()
            report["funded"]["split_on"] = split
            report["funded"]["scenarios"][2]["quantity_vs_refit"]["checks"]["positive_net"] = False
            result = review_quantity(report)
            self.assertEqual((result["unknown"], result["failed"]), (11, 0))

    def test_comparisons_preserve_the_denominator(self):
        report = _report()
        result = review_quantity(report)
        self.assertEqual(result["status"], "met_in_sample")
        self.assertEqual(len(result["checks"]), 11)
        self.assertFalse(result["verified_accuracy"] or result["trading_authority"] or result["automatic_promotion"])
        self.assertEqual(_report(), report)
        for key, value in (("unsupported", 1), ("scored", 1), ("no_higher_brier", 1)):
            report = _report()
            report["funded"]["scenarios"][1]["quantity_audit"]["refit"]["main"][key] = value
            self.assertEqual(review_quantity(report)["status"], "insufficient_evidence")
        report = _report()
        refit = report["funded"]["scenarios"][0]["quantity_audit"]["refit"]
        del refit["by_signal_year"]["2021"]
        self.assertEqual(review_quantity(report)["status"], "insufficient_evidence")

    def test_no_substitute_scenarios_or_reward_for_inactivity(self):
        for key, value in (("review", "none"), ("allocation", "skip"), ("stop", "adverse"), ("horizon", "positional"),
                           ("last_signal", "2024-05-07"), ("quantity_vs_refit", None)):
            report = _report()
            report["funded"]["scenarios"][2][key] = value
            self.assertEqual(review_quantity(report)["status"], "insufficient_evidence", key)
        for side in ("quantity", "refit"):
            report = _report()
            report["funded"]["scenarios"][2][side]["sales"]["completed"] = 0
            self.assertEqual(review_quantity(report)["status"], "insufficient_evidence")
        report = _report()
        report["funded"]["scenarios"][0]["quantity"]["reasons"]["quantity_unavailable"] = 1
        self.assertEqual(review_quantity(report)["status"], "insufficient_evidence")
        report = _report()
        report["funded"]["scenarios"].append(_case("earlier", "normal"))
        self.assertEqual(review_quantity(report)["status"], "insufficient_evidence")
        report.pop("funded")
        self.assertEqual(review_quantity(report)["unknown"], 11)

    def test_measured_failures_and_incomplete_comparisons_remain_visible(self):
        report = _report()
        cases = report["funded"]["scenarios"]
        cases[0]["quantity_vs_refit"]["checks"]["at_least_control_net"] = False
        cases[1]["quantity_audit"]["refit"]["all"]["lower_brier"] = False
        cases[2]["quantity"]["halt"] = {"reason": "gap"}
        verdict = review_quantity(report)
        self.assertEqual((verdict["status"], verdict["failed"], verdict["unknown"]), ("failed", 2, 1))


class QuantityPickerTests(unittest.TestCase):
    def test_tiny_change_is_preserved_before_rounding(self):
        index = QuantityIndex()

        def data(exact):
            case = {"probability": .5, "probability_exact": exact}
            return {"issuer": "A", "normal": case, "doubled": case}

        index.at = Mock(side_effect=[data("50000000000000000001/100000000000000000000"), data("1/2")])
        pair = index.compare(None, "swing", 1, None, 1, {}, {}, {}, {})
        self.assertEqual(pair["change_pp"]["normal"], 1e-18)

    def test_cli_isolated_order_and_comparison(self):
        cli = parser()

        def invoke(*args):
            return run(cli.parse_args(list(args)))

        with TemporaryDirectory() as root:
            demo = invoke("demo", "--format", "horizon-replay", "--market", "us", "--output", str(Path(root)/"trial"))
            inputs = ("--evidence", demo["evidence"], "--selector", "full",
                      "--book", demo["book"], "--study-id", demo["study_id"])
            args = (*inputs, "--as-of", demo["last_signal"])
            for extra in (("--order-size", "0"), ("--order-size", "1"), ("--order-size", "2147483648")):
                with self.assertRaisesRegex(ValueError, "order|horizon|swing"):
                    invoke("pick-stocks", *args, *extra)
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                invoke("serve", *args, "--quantity-model")
            base = invoke("pick-stocks", *args, "--horizon", "swing")
            result = invoke("pick-stocks", *args, "--horizon", "swing", "--order-size", "10")
            self.assertGreater(result["matched"], 0)
            for row, control in zip(result["matches"], base["matches"], strict=True):
                pair = row.pop("order_analysis")
                self.assertEqual(control, row)
                self.assertEqual(pair["current"]["signal_date"], demo["last_signal"])
                self.assertEqual(pair["current"]["quantity"], 10)
                for key in ("normal", "doubled"):
                    case = pair["current"][key]
                    self.assertGreater(case["required_cash"], 0)
                    self.assertGreater(case["planned_stop_loss"], 0)
                    self.assertIsNone(case["probability"])
                    self.assertIsNone(case["above_prior"])
                    self.assertTrue(case["reasons"])
                if pair["previous"]:
                    self.assertEqual(pair["previous"]["signal_date"], result["previous_date"])
            replay = invoke("replay-horizons", *args, "--quantity-model", "--detail-limit", "0")
            self.assertEqual(replay["evidence_id"], result["quantity_replay_id"])
            self.assertEqual(replay["quantity_model"]["overlap"]["swing"]["details"], [])
            detail = invoke("replay-horizons", *args, "--quantity-model", "--detail-limit", "1")
            self.assertEqual(replay["evidence_id"], detail["evidence_id"])
            self.assertEqual(replay["quantity_review"]["unknown"], 11)
            latest = (*inputs, "--as-of", demo["as_of"])
            expired = invoke("pick-stocks", *latest, "--horizon", "swing", "--order-size", "1")
            self.assertEqual(expired["matched"], 0)
            combined = invoke("replay-horizons", *latest, "--quantity-model", "--funded-horizons",
                              "--positive-feedback", "--rsi-momentum", "--retry-after-receipt")
            self.assertIn("quantity_review", combined)
            self.assertEqual(combined["quantity_review"]["status"], "insufficient_evidence")
            for case in combined["funded"]["scenarios"]:
                self.assertIn("quantity_audit", case)
                if case["costs"] == "normal":
                    self.assertIn("fixed_fill_stress", case)
                self.assertIn("quantity", case)
                self.assertIn("funded_matches", case)
