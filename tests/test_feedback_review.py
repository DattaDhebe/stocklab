"""Synthetic review boundaries and the agent-facing, as-of projection filter."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.feedback_picks import FeedbackIndex, _matches
from stock_pick_lab.feedback_review import decision_review
from stock_pick_lab.validation import _digest


def _sample(n=1):
    return {"normal": {"annual_positive": {
        "completed": n, "adjusted": 1, "unresolved": 1,
        "feedback_minus_refit": {"lower_profit_brier": True, "no_higher_sale_rise_brier": True,
                                 "profit": {"observed": -0.01, "lower": -0.2, "upper": 0.1}},
    }}}


def _case(period, cost):
    first, last = ("2020-03-01", "2022-12-30") if period == "earlier" else ("2023-01-04", "2023-04-03")
    account = {"complete": True, "halt": None, "sales": {"completed": 3}}
    return {
        "horizon": "swing", "allocation": "rank", "stop": "standard", "review": "first_close",
        "costs": cost, "cohort": period, "first_signal": first, "last_signal": last,
        "refit": deepcopy(account), "feedback": account,
        "feedback_vs_refit": {"checks": {"positive_net": True, "higher_net": True, "positive_expectancy": True,
                                         "profit_factor_above_1_5": True, "no_higher_drawdown": True}},
    }


def _report():
    return {
        "swing": {"positive_feedback": {"warmup_year": 2020, "main_years": [2021, 2022], "follow_up_year": 2023,
                   "comparison": {"main": _sample(2), "follow_up": _sample(),
                                  "by_signal_year": {str(i): _sample() for i in (2021, 2022, 2023)}}}},
        "funded": {"notice_input_supplied": True, "split_on": "2023-01-01",
                   "scenarios": [_case("earlier", "normal"), _case("earlier", "doubled"), _case("later", "normal")]},
    }


class DecisionTests(unittest.TestCase):
    def test_fixed_checks_and_missing_support(self):
        source = _report()
        result = decision_review(source)
        self.assertEqual(len(result["checks"]), 10)
        self.assertEqual(result["status"], "met_in_sample")
        self.assertFalse(result["verified_accuracy"] or result["automatic_promotion"] or result["trading_authority"])
        self.assertEqual(source, _report())
        self.assertEqual(result["isolated"]["main"]["unresolved"], 1)
        source["swing"]["positive_feedback"]["comparison"]["by_signal_year"].pop("2022")
        self.assertEqual(decision_review(source)["status"], "insufficient_evidence")
        source = _report()
        source["swing"]["positive_feedback"]["comparison"]["follow_up"]["normal"]["annual_positive"]["adjusted"] = 0
        self.assertEqual(decision_review(source)["status"], "insufficient_evidence")

    def test_no_cherry_picking_or_zero_fill_pass(self):
        for key, value in (("review", "second_close"), ("stop", "adverse"), ("first_signal", "2021-01-01"),
                           ("horizon", "positional"), ("feedback_vs_refit", None), ("allocation", "optimize")):
            source = _report()
            source["funded"]["scenarios"][0][key] = value
            self.assertEqual(decision_review(source)["status"], "insufficient_evidence", key)
        for side in ("refit", "feedback"):
            source = _report()
            source["funded"]["scenarios"][1][side]["sales"]["completed"] = 0
            self.assertEqual(decision_review(source)["status"], "insufficient_evidence")
        source = _report()
        source["funded"]["scenarios"].append(_case("later", "normal"))
        self.assertEqual(decision_review(source)["status"], "insufficient_evidence")
        source = _report()
        source["funded"]["notice_input_supplied"] = False
        self.assertEqual(decision_review(source)["status"], "insufficient_evidence")
        source.pop("funded")
        self.assertEqual(decision_review(source)["unknown"], 6)

    def test_a_measured_failure_stays_visible(self):
        source = _report()
        source["funded"]["scenarios"][0]["feedback_vs_refit"]["checks"]["higher_net"] = False
        source["funded"]["scenarios"].pop()
        review = decision_review(source)
        self.assertEqual((review["status"], review["failed"], review["unknown"]), ("failed", 1, 1))
        source = _report()
        sample = source["swing"]["positive_feedback"]["comparison"]["main"]["normal"]["annual_positive"]
        sample["feedback_minus_refit"]["lower_profit_brier"] = False
        self.assertEqual(decision_review(source)["status"], "failed")
        source = _report()
        source["funded"]["scenarios"][0]["feedback_vs_refit"]["checks"]["positive_expectancy"] = 0
        self.assertEqual(decision_review(source)["status"], "insufficient_evidence")


class PickerTests(unittest.TestCase):
    def test_filter_partitions_are_same_date_confirmations(self):
        for change in ("retained", "added", "removed", "both_vetoed", "original_rejection"):
            row = {"confirmation": change, "annual_positive": change != "original_rejection", "status": "adjusted"}
            self.assertEqual(_matches(row, "confirmed"), change in ("retained", "added"))
            self.assertEqual(_matches(row, "vetoed"), change in ("removed", "both_vetoed"))
            self.assertEqual(_matches(row, "original_positive"), change != "original_rejection")
            self.assertTrue(_matches(row, "adjusted"))
            for condition in ("added", "removed"):
                self.assertEqual(_matches(row, condition), change == condition)

    def test_later_labels_and_mutable_inputs_cannot_change_the_index(self):
        day = "2024-01-10"
        row = {"signal_date": day, "ticker": "XNAS:A", "rank": 1, "issuer": "ALPHA",
               "training_through": None, "score_training_through": None, "models": None}
        for name in ("training_through", "score_training_through"):
            with self.assertRaisesRegex(ValueError, "cutoff"):
                FeedbackIndex().record("swing", day, [{**row, name: day}])
        index = FeedbackIndex()
        index.record("swing", day, [row])
        report = {"feedback_review": {}, "context": {}, "study_id": "A", "reservation_set_id": "B",
                  "horizon_models_id": "C", "evidence_id": "D"}
        for period, rows in (("swing", [row]), ("positional", [])):
            report[period] = {"positive_feedback": {"projected": len(rows),
                              "projection_digest": _digest([_digest(item) for item in rows])}}
        row["training_through"] = day
        index.bind(report)
        with self.assertRaises(TypeError):
            index._rows["swing"][day]["XNAS:A"] = b"{}"
        view = {"date": day, "forecast": {"issuer": "ALPHA", "model_rank": 1,
                "horizons": {"swing": {"judgment": "abstained"}}}}
        pair = index.compare("swing", "reviewed", "XNAS:A", view, None)
        self.assertIsNone(pair["current"]["training_through"])
        pair["current"]["issuer"] = "CHANGED"
        self.assertEqual(index.compare("swing", "reviewed", "XNAS:A", view, None)["current"]["issuer"], "ALPHA")
        view["forecast"]["model_rank"] = 2
        with self.assertRaisesRegex(ValueError, "original forecast"):
            index.compare("swing", "reviewed", "XNAS:A", view, None)

    def test_research_filter_preserves_observations_and_levels(self):
        cli = parser()

        def invoke(*args):
            return run(cli.parse_args(list(args)))

        with TemporaryDirectory() as directory:
            demo = invoke("demo", "--market", "us", "--format", "horizon-replay", "--output", str(Path(directory)/"d"))
            inputs = ("--evidence", demo["evidence"], "--book", demo["book"], "--study-id", demo["study_id"],
                      "--selector", "full")
            cut = ("--as-of", demo["last_signal"])
            query = (*inputs, *cut, "--horizon", "swing")
            base = invoke("pick-stocks", *query)
            reviewed = invoke("pick-stocks", *query, "--feedback-filter", "reviewed")
            self.assertTrue(reviewed["matches"])
            for row, original in zip(reviewed["matches"], base["matches"], strict=True):
                pair = row.pop("feedback")
                self.assertEqual(row, original)
                self.assertEqual(pair["current"]["signal_date"], demo["last_signal"])
                self.assertEqual(pair["current"]["rank"], row["current"]["forecast"]["model_rank"])
                if pair["previous"]:
                    self.assertEqual(pair["previous"]["signal_date"], reviewed["previous_date"])
            later = invoke("pick-stocks", *inputs, "--as-of", demo["as_of"], "--horizon", "positional",
                           "--feedback-filter", "reviewed")
            self.assertEqual(later["matched"], 0)
            with self.assertRaisesRegex(ValueError, "horizon|swing"):
                invoke("pick-stocks", *inputs, *cut, "--feedback-filter", "reviewed")
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                invoke("serve", *inputs, *cut, "--positive-feedback")
            replay = invoke("replay-horizons", *inputs, *cut, "--positive-feedback", "--detail-limit", "0")
            self.assertEqual(replay["feedback_review"]["unknown"], 10)
            self.assertEqual(replay["evidence_id"], reviewed["feedback_replay_id"])
            strict = invoke("pick-stocks", *query, "--feedback-filter", "reviewed", "--retry-after-receipt")
            self.assertTrue(strict["feedback_retry_after_receipt"])
            self.assertNotEqual(reviewed["feedback_replay_id"], strict["feedback_replay_id"])
            with self.assertRaisesRegex(ValueError, "feedback"):
                invoke("pick-stocks", *query, "--retry-after-receipt")
