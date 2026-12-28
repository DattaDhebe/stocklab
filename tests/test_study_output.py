"""A plan must round-trip through the review reader before it takes a path."""

import json
import unittest
from datetime import date
from unittest.mock import patch

from stock_pick_lab import forecasts, study
from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.order_dashboard import write_order_dashboard
from stock_pick_lab.pick_dashboard import write_pick_dashboard
from stock_pick_lab.snapshot import capture
from stock_pick_lab.stop_study import prepare_stops
from tests import test_forecasts
from tests.test_evidence import fixture


class StudyOutputTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.base = self.case.base

    def test_a_stale_view_cannot_pin_the_wrong_cost_or_benchmark(self):
        expected = study.prepare_study(self.base, self.case.root / "original.json", 2)
        self.base.cost_bps += 1
        self.base.benchmark = "INDEX:OTHER"
        replay = study.prepare_study(self.base, self.case.root / "current.json", 2)
        self.assertEqual(expected, replay)
        self.assertEqual(self.base.benchmark, "INDEX:OTHER")

    def writers(self):
        case = self.case
        yield "study", lambda path: study.prepare_study(self.base, path, 2)
        yield "forecasts", lambda path: forecasts.prepare_forecasts(
            self.base, path, 2, case.model_id, case.days[249], .46, compress=True)
        annual = case.root / "annual.json"
        data = fixture(count=280)
        annual.write_text(json.dumps(data), encoding="utf8")
        last = max(s["date"] for s in data["sessions"] if s["date"].startswith("2025-"))
        base = load_evidence(annual, date.fromisoformat(last)).market(selector="full")
        yield "stops", lambda path: prepare_stops(base, path, 1, date(2027, 1, 1))

    def test_all_writers_honor_reader_limit_including_newline_before_creating_any_path(self):
        for label, write in self.writers():
            with self.subTest(writer=label):
                first = self.case.root / label
                output = write(first)
                path = first / "plan.study.json" if first.is_dir() else first
                size = path.stat().st_size
                self.assertTrue(path.read_bytes().endswith(b"\n"))
                self.assertEqual(study._load_plan(path)[1], output["study_id"])
                with patch.object(study, "_STUDY_LIMIT", size):
                    self.assertEqual(write(first.with_suffix(".retry")), output)
                second = first.with_suffix(".oversize")
                with patch.object(study, "_STUDY_LIMIT", size - 1):
                    with self.assertRaisesRegex(ValueError, "Study file exceeds"):
                        write(second)
                    self.assertFalse(second.exists())
                    with self.assertRaisesRegex(ValueError, "Study file exceeds"):
                        study._load_plan(path)

    def test_encoded_byte_budget_applies_to_unicode_and_reload_mismatch(self):
        path = self.case.root / "expanded"
        original = forecasts._spec

        def expanded(*args, **kwargs):
            return {**original(*args, **kwargs), "extra": "雪" * 340000}

        with patch.object(forecasts, "_spec", expanded), self.assertRaisesRegex(ValueError, "Study file exceeds"):
            dict(self.writers())["forecasts"](path)
        self.assertFalse(path.exists())
        with patch.object(study, "checked_float", return_value=.5), self.assertRaisesRegex(ValueError, "reload"):
            study.prepare_study(self.base, path, 1)
        self.assertFalse(path.exists())

    def test_library_study_exports_cannot_break_an_existing_forecast_book(self):
        case = self.case
        before = {f.name: f.read_bytes() for f in case.book.iterdir()}
        for label, write in [
            *self.writers(),
            ("capture", lambda p: capture(case.base, p, economic=True)),
            ("order", lambda p: write_order_dashboard({}, p)),
            ("pick", lambda p: write_pick_dashboard({}, p)),
            ("append", lambda p: extend_evidence(case.evidence, case.evidence, p)),
        ]:
            with self.subTest(writer=label), self.assertRaisesRegex(ValueError, "outside.*forecast"):
                write(case.book / f"{label}.html")
        self.assertEqual(before, {f.name: f.read_bytes() for f in case.book.iterdir()})
