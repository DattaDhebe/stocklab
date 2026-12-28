"""Fictional time receipts. No test keys or timestamps establish independent custody."""

import hashlib
import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.snapshot import _record
from stock_pick_lab.study import prepare_study, review_study
from tests.test_evidence import fixture

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None


@unittest.skipUnless(Ed25519PrivateKey, "Install the witness extra")
class StudyTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw().hex()
        self.evidence = self.folder / "panel.json"
        self.plan = self.folder / "plan.json"
        self.receipts = self.folder / "receipts.json"
        self.prepare()

    def prepare(self, *profile, delayed_signal=False):
        self.data = fixture(*profile, count=264)
        if delayed_signal:
            self.data["bars"][2 * 253]["received_at"] = self.data["sessions"][254]["close"]
            self.data["bars"][2 * 254]["low"] = 121
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        self.days = [date.fromisoformat(s["date"]) for s in self.data["sessions"]]
        self.market = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        self.base = self.market.at(252).market(selector="full")
        prepared = prepare_study(self.base, self.plan, 2)
        self.study_id = prepared["study_id"]
        self.assertEqual(self.study_id, hashlib.sha256(self.plan.read_bytes()).hexdigest())
        self.records, self.paths, self.signed = [], [], []
        for i in (253, 258):
            clock = self.market.at(i).cutoff
            record = _record(self.market, self.days[i], clock.isoformat(), 3, 5,
                             None, economic=True)
            path = self.folder / (str(i) + ".snapshot.json")
            path.write_text(json.dumps(record), encoding="utf8")
            self.records.append(record)
            self.paths.append(path)
            self.signed.append(self.sign(clock + timedelta(minutes=1), record))
        self.registration = self.sign(self.base.evidence.cutoff + timedelta(minutes=1))

    def sign(self, clock, record=None):
        when = clock.isoformat()
        if record:
            fields = {"date": record["cutoff"], "record_sha256": record["record_sha256"]}
            body = f"capture/{record['cutoff']}/{record['record_sha256']}"
        else:
            fields, body = {}, "registration"
        message = f"stock-pick-lab/study-v1/{self.study_id}/{body}/{when}".encode("ascii")
        return dict(fields, seen_utc=when, signature=self.key.sign(message).hex())

    def review(self, **kwargs):
        self.receipts.write_text(json.dumps({"format": 1, "study_id": self.study_id,
                                              "registration": self.registration,
                                              "captures": self.signed}), encoding="utf8")
        return review_study(kwargs.get("market", self.market), self.plan, self.receipts,
                            kwargs.get("paths", self.paths), kwargs.get("study_id", self.study_id),
                            kwargs.get("key", self.public))

    def test_bound_schedule_and_controls(self):
        report = self.review(paths=self.paths[::-1])
        self.assertFalse(report["verified_forward"])
        self.assertFalse(report["verified_accuracy"])
        self.assertEqual(report["witnessed_decisions"], 2)
        self.assertEqual(report["capture_timing"]["before_open"]["dates"], 2)
        self.assertEqual(report["capture_timing"]["at_or_after_open"]["dates"], 0)
        self.assertEqual(report["capture_timing"]["unknown"]["dates"], 0)
        self.assertIn("synthetic_inputs", report["limitations"])
        self.assertIn("shared_cash", report["schedule_comparison"]["normal"])
        self.assertEqual(report["normal"]["picks"]["completed"],
                         report["schedule_comparison"]["normal"]["top_3"]["completed"])
        args = parser().parse_args(["review-study", "--evidence", str(self.evidence),
                                    "--selector", "full", "--as-of", str(self.days[-1]),
                                    "--study", str(self.plan), "--receipts", str(self.receipts),
                                    "--study-id", self.study_id, "--witness-key", self.public,
                                    "--snapshots", *map(str, self.paths)])
        self.assertEqual(run(args), report)

    def test_cannot_cherry_pick_switch_witness_or_backdate(self):
        for kwargs in ({"paths": self.paths[1:]}, {"study_id": "a" * 64},
                       {"key": Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()},
                       {"market": self.market.at(262).market(selector="full")},
                       {"market": self.market.at(263).market(min_turnover=19, selector="full")}):
            with self.subTest(keys=kwargs.keys()), self.assertRaises(ValueError):
                self.review(**kwargs)
        original = self.signed[0].copy()
        self.signed[0]["seen_utc"] = self.market.at(253).cutoff.isoformat()
        with self.assertRaisesRegex(ValueError, "signature"):
            self.review()
        self.signed[0] = original
        self.signed[1] = self.signed[0]
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.review()

    def test_strict_deadlines_international(self):
        for profile in [("XTKS", "Asia/Tokyo", "JPY"), ("XLON", "Europe/London", "GBP"),
                        ("BSE", "Asia/Kolkata", "INR")]:
            with self.subTest(venue=profile[0]):
                self.plan = self.folder / (profile[0] + ".json")
                self.prepare(*profile)
                self.assertEqual(self.review()["witnessed_decisions"], 2)
                start = self.market.evidence._source.calendar[self.days[253]].opening
                timely = self.registration
                self.registration = self.sign(start)
                with self.assertRaisesRegex(ValueError, "registration"):
                    self.review()
                self.registration = timely
                next_open = self.market.evidence._source.calendar[self.days[254]].opening
                for when in (self.market.at(253).cutoff - timedelta(seconds=1), next_open):
                    self.signed[0] = self.sign(when, self.records[0])
                    with self.assertRaisesRegex(ValueError, "deadline"):
                        self.review()

    def test_future_calendar_pinned_future_prices_excluded(self):
        self.data["bars"] = self.data["bars"][:506]
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        other = self.folder / "replica.json"
        result = prepare_study(load_evidence(self.evidence, self.days[252]).market(selector="full"),
                               other, 2)
        self.assertEqual(result["study_id"], self.study_id)
        with self.assertRaises(ValueError):
            prepare_study(self.base, self.plan, 3)
        self.data["sessions"][254]["open"] = self.data["sessions"][254]["open"].replace("09:", "10:")
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        changed = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        with self.assertRaisesRegex(ValueError, "study"):
            self.review(market=changed)

    def test_cannot_rewrite_the_plan_or_relax_settings(self):
        with self.assertRaises(FileExistsError):
            prepare_study(self.base, self.plan, 2)
        plan = json.loads(self.plan.read_bytes())
        plan["windows"] = 1
        self.plan.write_text(json.dumps(plan), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "study"):
            self.review()

    def test_plan_cli_and_cutoff_cannot_drift(self):
        copy = self.folder / "plan-copy.json"
        args = parser().parse_args(["prepare-study", "--evidence", str(self.evidence),
                                    "--selector", "full", "--as-of", str(self.days[252]),
                                    "--windows", "2", "--output", str(copy)])
        self.assertEqual(run(args)["study_id"], self.study_id)
        self.evidence.write_text(json.dumps(fixture(count=265)), encoding="utf8")
        after = date.fromisoformat(fixture(count=265)["sessions"][-1]["date"])
        late = load_evidence(self.evidence, after).market(selector="full")
        with self.assertRaisesRegex(ValueError, "last exit"):
            self.review(market=late)

    def test_study_discloses_itemized_assumptions_even_with_zero_proportional_rate(self):
        self.data.pop("cost_bps")
        charges = {"version": 1, "buy": [], "sell": [{"name": "service", "fixed": 1, "increment": 1}]}
        self.data["charges"] = charges
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        base = load_evidence(self.evidence, self.days[252]).market(selector="full")
        plan = prepare_study(base, self.folder / "tariff.json", 2)["plan"]
        self.assertEqual(plan["charges"], charges)

    def test_mutable_derived_view_cannot_rewrite_an_exit(self):
        report = self.review()
        series = self.market.series["XNAS:007.A"]
        last = series[self.days[-1]]
        series[self.days[-1]] = replace(last, low=1)
        self.assertEqual(self.review(), report)

    def test_missing_final_prices_disclosed_for_both_scenarios(self):
        self.data["bars"] = self.data["bars"][:-2]
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        partial = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        report = self.review(market=partial)
        for scenario in ("normal", "doubled"):
            for key in ("outcomes", "controls", "benchmark"):
                self.assertIn(f"{scenario}_incomplete_{key}", report["limitations"])

    def test_witnessed_abstention_for_a_missing_signal_is_disclosed(self):
        self.assertNotIn("incomplete_decision_coverage", self.review()["limitations"])
        self.plan = self.folder / "late.study.json"
        self.prepare(delayed_signal=True)
        result = self.review()
        self.assertEqual(result["mature_dates"], 2)
        self.assertEqual(result["normal"]["picks"]["completed"], 1)
        self.assertEqual(result["normal"]["picks"]["wins"], 1)
        self.assertEqual(result["normal"]["picks"]["unresolved"], 0)
        self.assertEqual(result["decision_coverage"]["abstentions_with_gaps"], 1)
        self.assertIn("incomplete_decision_coverage", result["limitations"])
        self.assertNotIn("normal_incomplete_outcomes", result["limitations"])
        self.assertFalse(result["verified_accuracy"])

    def test_preexisting_review_cannot_be_added_after_registration(self):
        self.data["sessions"][261].update(
            calendar_known_at=self.data["sessions"][250]["open"],
            calendar_expires_at=self.data["sessions"][260]["close"])
        self.evidence.write_text(json.dumps(self.data), encoding="utf8")
        altered = load_evidence(self.evidence, self.days[-1]).market(selector="full")
        with self.assertRaisesRegex(ValueError, "study"):
            self.review(market=altered)
