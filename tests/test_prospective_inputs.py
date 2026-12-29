"""A changed local source cannot authorize a new prospective record or a successful retry."""

import json
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab import forecasts, snapshot, stop_study, study
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.horizons import fictional_models
from tests import test_forecasts, test_stop_reference
from tests.test_evidence import fixture


def contents(book):
    return {path.name: path.read_bytes() for path in book.iterdir()}


def replace_once(path, old, new):
    # Preserve size and mtime so a check of only the file metadata is insufficient.
    stamp = path.stat()
    original = path.read_bytes()
    changed = original.replace(old, new, 1)
    if changed == original or len(original) != len(changed):
        raise AssertionError("Expected a same-length change to the synthetic input")
    path.write_bytes(changed)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))


def change_history(path):
    replace_once(path, b'"volume": 300000', b'"volume": 300001')


def change_after(module, name, path, change=change_history):
    run = getattr(module, name)

    def changed(*args, **kwargs):
        value = run(*args, **kwargs)
        change(path)
        return value

    return patch.object(module, name, side_effect=changed)


class ProspectiveInputTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def register(self, base, path):
        return forecasts.prepare_forecasts(base, path, 2, self.case.model_id, self.case.days[249], .46)

    def reload_case(self):
        c = self.case
        c.evidence.write_text(json.dumps(c.data), encoding="utf8")
        c.market = load_evidence(c.evidence, c.days[-1]).market(selector="full")

    def writers(self):
        yield study, "_plan_bytes", lambda base, path: study.prepare_study(base, path, 2)
        yield forecasts, "_plan_bytes", self.register
        yield snapshot, "_record", lambda base, path: snapshot.capture(base, path, economic=True)

    def test_changed_or_missing_evidence_blocks_each_new_output(self):
        c = self.case
        before = contents(c.book)
        for action in (change_history, lambda p: p.unlink()):
            self.reload_case()
            base = c.view(252)
            action(c.evidence)
            for module, _, write in self.writers():
                with self.subTest(kind=module.__name__, exists=c.evidence.exists()):
                    output = c.root / f"{module.__name__}-{c.evidence.exists()}"
                    with self.assertRaises(ValueError):
                        write(base, output)
                    self.assertFalse(output.exists())
            with self.subTest(reserve=True, exists=c.evidence.exists()):
                with self.assertRaises(ValueError):
                    c.reserve(253)
                self.assertEqual(contents(c.book), before)

    def test_changed_source_during_preparation_leaves_no_new_study_or_capture(self):
        c = self.case
        for module, hook, write in (
            *self.writers(),
            (stop_study, "_plan_bytes", lambda base, path: stop_study.prepare_stops(base, path, 1, date(2027, 1, 1))),
        ):
            with self.subTest(writer=module.__name__):
                source, data, through = c.evidence, c.data, c.days[252]
                if module is stop_study:
                    data = fixture(count=280)
                    through = date(2025, 12, 31)
                source.write_text(json.dumps(data), encoding="utf8")
                base = load_evidence(source, through).market(selector="full")
                output = c.root / module.__name__
                with change_after(module, hook, source) as changed, self.assertRaises(ValueError):
                    write(base, output)
                changed.assert_called_once()
                self.assertFalse(output.exists())

    def test_existing_study_book_and_capture_are_never_overwritten(self):
        c = self.case
        before = contents(c.book)
        for module, _, write in self.writers():
            with self.subTest(writer=module.__name__):
                output = c.book if module is forecasts else c.root / module.__name__
                if module is not forecasts:
                    output.write_bytes(b"earlier record")
                with self.assertRaises((FileExistsError, ValueError)):
                    write(c.base, output)
                if module is not forecasts:
                    self.assertEqual(output.read_bytes(), b"earlier record")
        self.assertEqual(contents(c.book), before)

    def test_changed_reference_plan_blocks_stop_study_without_opening_future_scores(self):
        control = test_stop_reference.RecordedControlTests()
        self.addCleanup(control.doCleanups)
        control.setUp()
        control.example()
        path = control.book / forecasts._PLAN
        with (change_after(stop_study, "_plan_bytes", path, lambda p: replace_once(p, b"\n", b" ")) as changed,
              self.assertRaises(ValueError)):
            control.prepare()
        changed.assert_called_once()
        self.assertFalse(control.plan.exists())

    def test_source_changed_during_flush_keeps_the_destination_free(self):
        c = self.case
        before = set(c.root.iterdir())
        with change_after(os, "fsync", c.evidence) as changed, self.assertRaises(ValueError):
            study.prepare_study(c.base, c.root / "study.json", 2)
        changed.assert_called_once()
        self.assertEqual(set(c.root.iterdir()), before)

    def test_change_after_link_reports_visible_record_and_leaves_no_staging_file(self):
        c = self.case
        output = c.root / "study.json"
        before = set(c.root.iterdir())
        with change_after(os, "link", c.evidence), self.assertRaisesRegex(ValueError, "published") as error:
            study.prepare_study(c.base, output, 2)
        self.assertEqual(set(c.root.iterdir()), before | {output})
        self.assertNotIn(str(c.root), str(error.exception))
        self.assertNotIn(str(c.root), str(json.loads(output.read_bytes())))
        self.assertEqual(study._load_plan(output)[0]["base_input_id"], c.base.evidence.input_id)

    def test_registration_rechecks_both_optional_sources_after_plan_validation(self):
        c = self.case
        training = {"format": 1, "model_id": "c3" * 32, "trained_through": str(c.days[245]),
                    "dates": [{"date": str(c.days[200]), "known_on": str(c.days[205]),
                               "wins": 1, "sale_rises": 2, "completed": 4}]}
        profit, models = c.root / "training.json", c.root / "models.json"
        for path, change in (
            (profit, lambda p: replace_once(p, b'"wins": 1', b'"wins": 2')),
            (models, lambda p: replace_once(p, b'"profit_prior": 0.32', b'"profit_prior": 0.31')),
        ):
            with self.subTest(source=path.name):
                profit.write_text(json.dumps(training), encoding="utf8")
                models.write_text(json.dumps(fictional_models(c.base.as_of)), encoding="utf8")
                book = c.root / path.stem
                with change_after(forecasts, "_plan_bytes", path, change) as changed, self.assertRaises(ValueError):
                    forecasts.prepare_forecasts(c.base, book, 2, c.model_id, c.days[249], .46,
                                                profit_reference=profit, horizon_models=models)
                changed.assert_called_once()
                self.assertFalse(book.exists())

    def test_submitted_files_must_still_match_after_reservation_validation(self):
        c = self.case
        view = c.view(253)
        for index, change in (
            # Semantically identical JSON can still be different source bytes.
            (0, lambda p: replace_once(p, b'": ', b'":\t')),
            (1, lambda p: replace_once(p, b'"probability": 0.75', b'"probability": 0.25')),
        ):
            with self.subTest(source=index):
                files = c.inputs(253)
                book = c.root / f"submission-{index}"
                plan = self.register(c.base, book)
                before = contents(book)
                with (patch.object(forecasts, "_now", return_value=view.evidence.cutoff),
                      change_after(forecasts, "_reservation", files[index], change) as changed,
                      self.assertRaises(ValueError)):
                    forecasts.reserve_forecast(view, book, plan["study_id"], *files)
                changed.assert_called_once()
                self.assertEqual(contents(book), before)

    def check_interrupted_write(self, hook):
        c = self.case
        before = contents(c.book)
        with change_after(forecasts, hook, c.evidence) as changed, self.assertRaises(ValueError):
            c.reserve(253)
        changed.assert_called_once()
        for name, body in before.items():
            self.assertEqual((c.book / name).read_bytes(), body)
        if contents(c.book) != before:
            # A surviving partial record must stay untrusted even after restoring the source.
            self.reload_case()
            with self.assertRaises(ValueError):
                c.review()

    def test_source_changes_after_reservation_body_before_receipt(self):
        self.check_interrupted_write("_save_record")
        self.assertFalse(list(self.case.book.glob("*.receipt.json")))

    def test_change_after_receipt_verification_cannot_publish_a_trusted_pair(self):
        self.check_interrupted_write("_confirm_writes")

    def test_source_change_after_publication_reports_the_existing_pair(self):
        c = self.case
        unlink = Path.unlink
        pending = c.book / f"{c.days[253]}.receipt.pending"

        def release(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == pending:
                change_history(c.evidence)

        with patch.object(Path, "unlink", release), self.assertRaisesRegex(ValueError, "(?i)published"):
            c.reserve(253)
        published = contents(c.book)
        self.assertNotIn(pending.name, published)
        self.assertIn(f"{c.days[253]}.reservation.json", published)
        self.assertIn(f"{c.days[253]}.receipt.json", published)
        self.reload_case()
        self.assertTrue(c.reserve(253)["reused"])
        self.assertEqual(contents(c.book), published)

    def test_retry_rechecks_source_after_comparison_and_preserves_existing_bytes(self):
        c = self.case
        c.reserve(253)
        before = contents(c.book)
        with change_after(forecasts, "_unchanged", c.evidence) as changed, self.assertRaises(ValueError):
            c.reserve(253)
        changed.assert_called_once()
        self.assertEqual(contents(c.book), before)
        c.evidence.unlink()
        with self.assertRaises(ValueError):
            c.reserve(253)
        self.assertEqual(contents(c.book), before)

    def test_fresh_reload_of_later_prices_preserves_frozen_ids_and_exact_retry(self):
        c = self.case
        first = c.reserve(253)
        before = contents(c.book)
        c.data["bars"][-2]["volume"] += 1
        self.reload_case()
        self.assertEqual(self.register(c.view(252), c.root / "copy")["study_id"], c.study_id)
        retry = c.reserve(253)
        self.assertTrue(retry["reused"])
        self.assertEqual(retry["reservation_id"], first["reservation_id"])
        self.assertEqual(contents(c.book), before)
