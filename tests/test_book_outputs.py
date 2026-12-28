"""A successful CLI export must leave the original forecast directory readable."""

import json
import unittest
from contextlib import chdir
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from tests import test_forecasts


class BookOutputTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.book = self.case.book
        self.base = ("--evidence", self.case.evidence, "--selector", "full", "--as-of", self.case.days[252])

    def invoke(self, *args):
        return run(parser().parse_args(list(map(str, args))))

    def blocked(self, *args):
        def entries():
            return {p: p.read_bytes() if p.is_file() else None for p in self.book.rglob("*")}
        before = entries()
        with self.assertRaisesRegex(ValueError, "outside.*forecast"):
            self.invoke(*args)
        self.assertEqual(before, entries())

    def test_order_dashboard_cannot_break_a_completed_compressed_book(self):
        with TemporaryDirectory() as root:
            demo = self.invoke("demo", "--format", "horizon-replay", "--market", "uk", "--compress",
                               "--output", Path(root) / "demo")
            self.book = Path(demo["book"])
            args = ("--book", self.book, "--study-id", demo["study_id"], "--selector", "full",
                    "--evidence", demo["evidence"], "--as-of", demo["as_of"])
            prior = self.invoke("review-forecasts", *args)
            self.assertEqual(prior["elapsed_dates"], 6)
            replay = ("replay-horizons", *args, "--funded-horizons", "--order-dashboard")
            self.blocked(*replay, self.book / "orders.html")
            sibling = self.book.parent / "orders.html"
            self.invoke(*replay, sibling)
            self.assertTrue(sibling.is_file())
            self.assertEqual(prior, self.invoke("review-forecasts", *args))

    def test_pick_dashboard_and_unrelated_commands_cannot_add_files(self):
        for args in (
            ("pick-stocks", *self.base, "--book", self.book, "--study-id", self.case.study_id,
             "--affordable-first", "--pick-dashboard", self.book / "picks.html"),
            ("capture", *self.base, "--output", self.book / "capture.json"),
            ("prepare-study", *self.base, "--windows", 2, "--output", self.book / "study.json"),
            ("demo", "--format", "forecasts", "--output", self.book / "demo"),
            ("prepare-forecasts", *self.base, "--windows", 2, "--model-id", self.case.model_id,
             "--trained-through", self.case.days[249], "--rise-prior", .46, "--book", self.book / "new"),
        ):
            with self.subTest(command=args[0]):
                self.blocked(*args)

    def test_reject_outputs_before_loading_inputs_or_creating_lock_files(self):
        missing = self.case.root / "no-input"
        for args in (
            ("review-trial", "--manifest", missing, "--checkpoint", self.book / "checkpoint"),
            ("extend-evidence", "--base", missing, "--batch", missing, "--output", self.book / "data"),
            ("collect", missing, "--output", self.book / "data"),
            ("replay-intraday", "--input", missing, "--output", self.book / "minutes"),
            ("prepare-stops", *self.base, "--windows", 1, "--holdout-start", "2027-01-01",
             "--output", self.book / "stops"),
        ):
            with self.subTest(command=args[0]):
                self.blocked(*args)

    def test_default_dashboard_and_relative_parent(self):
        with chdir(self.book):
            self.blocked("dashboard", "--demo", "india")
            self.blocked("demo", "--output", Path("..") / self.book.name / "bars.csv")
            self.invoke("demo", "--output", "../bars.csv")
            self.assertTrue(Path("../bars.csv").is_file())

    def test_setup_preview_stays_read_only_and_nested_agent_files_are_protected(self):
        with chdir(self.book):
            self.assertFalse(self.invoke("setup", "--agent", "codex")["applied"])
            self.blocked("setup", "--agent", "codex", "--apply")
            self.blocked("setup", "--agent", "claude", "--skill", "--apply")
        self.book = self.book.rename(self.case.root / ".github")
        self.blocked("setup", "--agent", "copilot", "--project", self.case.root, "--apply")

    def test_aliased_parent_is_the_same_book(self):
        link = self.case.root / "alias"
        try:
            link.symlink_to(self.book, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                self.skipTest(f"Directory links unavailable: {exc}")
            import _winapi
            _winapi.CreateJunction(str(self.book), str(link))
        self.blocked("demo", "--output", link / "bars.csv")

    def test_plain_study_and_unrelated_plan_name_do_not_claim_the_directory(self):
        plan = self.case.root / "plan.study.json"
        self.invoke("prepare-study", *self.base, "--windows", 2, "--output", plan)
        for name, raw in enumerate((plan.read_bytes(), json.dumps({"format": 1}).encode(), b"unrelated")):
            plan.write_bytes(raw)
            self.invoke("demo", "--output", self.case.root / f"bars-{name}.csv")
            self.assertEqual(plan.read_bytes(), raw)

    def test_legitimate_reservation_retry_and_status_still_work(self):
        c = self.case
        snap, forecasts = c.inputs(253)
        args = ("--evidence", c.evidence, "--selector", "full", "--as-of", c.days[253],
                "--book", self.book, "--study-id", c.study_id)
        with patch("stock_pick_lab.forecasts._now", return_value=c.market.at(253).cutoff + timedelta(seconds=2)):
            for retry in (False, True):
                saved = self.invoke("reserve-forecast", *args, "--snapshot", snap, "--forecasts", forecasts)
                self.assertIs(saved["reused"], retry)
            self.assertEqual(self.invoke("forecast-status", *args)["current"]["state"], "recorded")
