"""A previously recorded forecast book is a separate, frozen control."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import prepare_forecasts
from stock_pick_lab.stop_metrics import stop_scores
from stock_pick_lab.stop_study import prepare_stops, review_stops


class RecordedControlTests(unittest.TestCase):
    def test_pairing_only_adds_comparisons_against_the_same_recorded_sales(self):
        def pair(p, q):
            return {"profit_probability": p, "sale_rise_probability": q}

        # The external estimates can violate model ordering. The funding gate
        # handles that case, but grading may not discard its measured errors.
        rows = [(date(2024, 2, 2), True, False, {
            "control": pair(.25, .5), "with_stop": pair(.25, .75),
            "recorded": pair(.75, .25), "prior": pair(.5, .5)})]
        result = stop_scores(rows, recorded=True)
        self.assertEqual(result["sale_rise"]["with_stop_minus_recorded"]["brier"], -.5)
        self.assertEqual(result["profit"]["control_minus_recorded"]["brier"], -.5)
        self.assertEqual(result["sale_rise"]["with_stop_minus_control"]["brier"], -.1875)
        self.assertEqual(result["profit"]["recorded"]["scored"], 1)
        with self.assertRaises(ValueError):
            stop_scores(rows)
        rows[0][3]["recorded"]["sale_rise_probability"] = None
        with self.assertRaises(ValueError):
            stop_scores(rows, recorded=True)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cli = parser()
        self.plan = self.root / "annual.study.json"

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def example(self):
        demo = self.invoke("demo", "--format", "stop-controls", "--market", "us", "--output", str(self.root / "trial"))
        self.book = Path(demo["book"])
        self.ref = demo["study_id"]
        self.inputs = ["--selector", "full", "--evidence", demo["evidence"]]
        self.base = load_evidence(Path(demo["evidence"]), date.fromisoformat(demo["base"])).market(selector="full")
        self.end = load_evidence(Path(demo["evidence"]), date.fromisoformat(demo["as_of"])).market(selector="full")
        self.holdout = date.fromisoformat(demo["holdout_start"])
        return demo

    def prepare(self, *args):
        return self.invoke("prepare-stops", *self.inputs, "--as-of", str(self.base.as_of),
                           "--windows", "6", "--holdout-start", str(self.holdout),
                           "--reference-id", self.ref, "--reference-book", str(self.book), "--output", str(self.plan),
                           *args)

    def test_reproduces_the_original_joint_ledger_and_keeps_primary_sample(self):
        demo = self.example()
        files = {f: f.read_bytes() for f in self.book.iterdir()}
        prior = self.invoke("review-forecasts", *self.inputs, "--as-of", demo["as_of"],
                            "--book", str(self.book), "--study-id", self.ref)
        plan = self.prepare("--reference-set-id", prior["reservation_set_id"])
        self.assertEqual(plan["plan"]["reference_id"], self.ref)
        self.assertNotIn(str(self.root), str(plan))
        reference = prior["funded_profit"]
        report = self.invoke("review-stops", *self.inputs, "--as-of", demo["as_of"], "--study", str(self.plan),
                             "--study-id", plan["study_id"], "--reference-book", str(self.book))
        self.assertEqual(report["status"], "diagnostic_only")
        self.assertFalse(report["verified_accuracy"])
        self.assertFalse(report["blocked_by"])
        control = report["recorded"]
        self.assertTrue(control["reservation_set_pinned"])
        self.assertEqual(control["reservation_set_id"], prior["reservation_set_id"])
        self.assertEqual(control["study_id"], self.ref)
        self.assertEqual(control["model_id"], reference["reference"]["model_id"])
        self.assertNotEqual(control["model_id"], control["direction_model_id"])
        self.assertEqual(control["dates"], 6)
        self.assertTrue(control["reproduced"])
        self.assertEqual(control["coverage"], reference["joint"]["coverage"])
        for key in ("top_1", "top_3", "eligible_pool"):
            primary = report["comparison"][key]
            same = control["comparison"][key]
            self.assertGreater(same["sales"], 0)
            self.assertEqual(primary["sales"], same["sales"] + same["without_recorded_pair"])
            self.assertEqual(same["sales"], same["profit"]["recorded"]["scored"])
            self.assertIn("with_stop_minus_recorded", same["sale_rise"])
        self.assertGreater(control["comparison"]["top_3"]["without_recorded_pair"], 0)
        for cost, case in report["funded"].items():
            self.assertEqual(case["recorded"]["account"], reference["joint"][cost]["account"])
            self.assertEqual(case["original"]["account"], reference[cost]["original"])
            for name in ("control", "with_stop"):
                delta = case[name]["account"]["ending_cash"] - case["recorded"]["account"]["ending_cash"]
                self.assertAlmostEqual(case[name]["vs_recorded"]["full_net_difference"], delta)
                bridge = case[name]["vs_recorded"]["bridge"]
                self.assertAlmostEqual(sum(bridge[k]["net_effect"] for k in ("omitted", "shared", "added")), delta)
        self.assertEqual(files, {f: f.read_bytes() for f in self.book.iterdir()})

    def test_incompatible_plans_and_optional_substitution_are_refused(self):
        self.example()
        wrong = self.root / "wrong.forecast-book"
        other = prepare_forecasts(self.base, wrong, 6, "de" * 32, self.base.as_of, .5)
        for kwargs in ({"reference_book": self.book}, {"reference_id": self.ref},
                       {"reference_id": self.ref, "reference_book": self.book, "capital": 50000},
                       {"reference_id": other["study_id"], "reference_book": wrong},
                       {"reference_id": "ff" * 32, "reference_book": self.book}):
            with self.assertRaises(ValueError):
                prepare_stops(self.base, self.plan, 6, self.holdout, **kwargs)
            self.assertFalse(self.plan.exists())
        with self.assertRaises(ValueError):
            prepare_stops(self.base, self.plan, 5, self.holdout, reference_book=self.book, reference_id=self.ref)
        study = self.prepare()["study_id"]
        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("trained")):
            for book in (None, wrong):
                with self.assertRaises(ValueError):
                    review_stops(self.end, self.plan, study, reference_book=book)
            plain = self.root / "plain.study.json"
            plain_id = prepare_stops(self.base, plain, 6, self.holdout)["study_id"]
            with self.assertRaises(ValueError):
                review_stops(self.end, plain, plain_id, reference_book=self.book)

    def test_pending_missing_and_altered_records_do_not_supply_a_baseline(self):
        demo = self.example()
        study = self.prepare()["study_id"]
        day = demo["first_signal"]
        path = self.book / (day + ".reservation.json")
        receipt = self.book / (day + ".receipt.json")
        altered = json.loads(path.read_bytes())
        with patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("trained")):
            early = load_evidence(Path(demo["evidence"]), date.fromisoformat(day)).market(selector="full")
            self.assertEqual(review_stops(early, self.plan, study, reference_book=self.book)["status"], "pending")
            key = next(iter(altered["profit_scores"]))
            altered["profit_scores"][key]["profit_probability"] = .1234
            path.write_text(json.dumps(altered))
            with self.assertRaises(ValueError):
                review_stops(self.end, self.plan, study, reference_book=self.book)
            path.unlink()
            receipt.unlink()
            missing = review_stops(self.end, self.plan, study, reference_book=self.book)
            self.assertIn("missing_recorded_forecasts", missing["blocked_by"])
            self.assertEqual(missing["recorded"]["missing_dates"], [day])
            self.assertIsNone(missing["funded"])
            self.assertFalse(missing["recorded"]["reproduced"])

    def test_reservation_set_can_be_pinned_independently_of_the_model_identity(self):
        demo = self.example()
        audit = self.invoke("review-forecasts", *self.inputs, "--as-of", demo["as_of"],
                            "--book", str(self.book), "--study-id", self.ref)
        frozen = audit["reservation_set_id"]
        self.assertEqual(len(frozen), 64)
        with self.assertRaises(ValueError):
            prepare_stops(self.base, self.plan, 6, self.holdout, reference_set_id=frozen)
        plan = prepare_stops(self.base, self.plan, 6, self.holdout, reference_book=self.book,
                             reference_id=self.ref, reference_set_id="de" * 32)
        with (patch("stock_pick_lab.stop_study.fit_pair", side_effect=AssertionError("trained")),
              self.assertRaisesRegex(ValueError, "reservation set")):
            review_stops(self.end, self.plan, plan["study_id"], reference_book=self.book)
