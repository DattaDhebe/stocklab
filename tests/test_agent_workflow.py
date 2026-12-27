"""No confidential data or client accounts required."""
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from tests.test_evidence import fixture


class WorkflowTest(unittest.TestCase):
    def test_cli_calendar_and_model_dates_require_unambiguous_local_days(self):
        cli = parser()
        base = ["prepare-forecasts", "--book", "book", "--model-id", "ab" * 32,
                "--evidence", "test.json", "--rise-prior", ".5", "--windows", "1"]
        for invalid in ("20250105", "2025-W01-7", "2025W017", "2025-02-29"):
            for flag in ("--as-of", "--trained-through"):
                dates = {"--as-of": "2025-01-05", "--trained-through": "2025-01-05"}
                dates[flag] = invalid
                with self.subTest(day=invalid, field=flag), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    cli.parse_args(base + [part for pair in dates.items() for part in pair])

    def test_inspect_a_retained_wheel_uses_only_the_supplied_record_and_artifact(self):
        command = parser().parse_args(["verify-release", "--record", "example.snapshot.json",
                                       "--wheel", "example.whl"])
        self.assertEqual((command.record, command.wheel), (Path("example.snapshot.json"), Path("example.whl")))
        with self.assertRaises((OSError, ValueError)):
            run(command)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.evidence = Path(directory.name, "market.json")
        self.saved = Path(directory.name, "decisions.snapshot.json")
        self.rows = fixture(count=258)
        self.evidence.write_text(json.dumps(self.rows))

    def command(self, command, day, *args):
        stamp = self.rows["sessions"][day]["date"]
        flags = [command, "--evidence", str(self.evidence), "--as-of", stamp,
                 "--selector", "full", *map(str, args)]
        result = run(parser().parse_args(flags))
        json.dumps(result, allow_nan=False)
        return result

    def test_manifest_to_frozen_outcomes(self):
        a = self.command("capture", -6, "--policy", "economic", "--output", self.saved)
        self.assertEqual(a["selected"], ["XNAS:007.A"])
        self.assertEqual(a["settings"]["cost_bps"], 17)
        self.assertEqual(self.command("evaluate", -2, "--snapshot", self.saved)["sessions_needed"], 1)
        result = self.command("evaluate", -1, "--snapshot", self.saved)
        self.assertEqual(result["status"], "evaluated")
        self.assertEqual(len(result["outcomes"]), 1)
        self.assertFalse(result["verified_forward"])
        self.assertEqual(self.command("data-health", -6)["context"]["input_id"], a["input_sha256"])
        receipt = json.loads(self.saved.read_text())
        receipt["choices"]["choices"][0]["quantity"] += 1
        self.saved.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.command("evaluate", -1, "--snapshot", self.saved)

    def test_incompatible_settings_fail_closed(self):
        for command, options in [
            ("overview", ["--exchange", "NSE"]),
            ("screen", ["--benchmark", "INDEX:OTHER"]),
            ("capture", ["--output", self.saved, "--policy", "economic", "--horizon", "4"]),
            ("backtest", []),
        ]:
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.command(command, -1, *options)
        self.assertFalse(self.saved.exists())

    def test_nonstandard_decision_clock_cannot_enter_fixed_calendar_archive(self):
        from datetime import date, datetime, timedelta

        from stock_pick_lab.evidence import load_evidence
        from stock_pick_lab.snapshot import capture
        session = self.rows["sessions"][-6]
        later = datetime.fromisoformat(session["decision"]) + timedelta(minutes=10)
        market = load_evidence(self.evidence, date.fromisoformat(session["date"]), later).market()
        with self.assertRaisesRegex(ValueError, "decision"):
            capture(market, self.saved, economic=True)
        self.assertFalse(self.saved.exists())

    def test_future_receipt_does_not_make_a_capture(self):
        from datetime import UTC, datetime
        from unittest.mock import patch

        with patch("stock_pick_lab.snapshot.datetime") as clock:
            clock.now.return_value = datetime(2020, 1, 1, tzinfo=UTC)
            with self.assertRaisesRegex(ValueError, "decision"):
                self.command("capture", -1, "--output", self.saved)
        self.assertFalse(self.saved.exists())

    def test_provider_history_correction_and_price_revision(self):
        self.command("capture", -6, "--policy", "economic", "--output", self.saved)
        prior = self.rows["bars"][22]
        # A correction received only after the decision must not rewrite the screen.
        self.rows["bars"].append(dict(prior, close=prior["high"],
                                      received_at=self.rows["sessions"][-1]["decision"]))
        self.evidence.write_text(json.dumps(self.rows))
        self.assertEqual(self.command("evaluate", -1, "--snapshot", self.saved)["status"], "evaluated")
        prior["volume"] += 1
        self.evidence.write_text(json.dumps(self.rows))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.command("evaluate", -1, "--snapshot", self.saved)
