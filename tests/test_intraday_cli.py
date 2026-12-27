"""Offline minute evidence runs independently of the configured daily snapshot."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run


class IntradayCommandTests(unittest.TestCase):
    def test_fictional_minute_history_and_matching_audit(self):
        cli = parser()
        with TemporaryDirectory() as folder:
            for market in ("india", "us", "uk", "japan"):
                path = Path(folder, market + ".json")
                demo = cli.parse_args(["demo", "--format", "intraday", "--market", market, "--output", str(path)])
                self.assertTrue(run(demo)["synthetic"])
                with self.assertRaises(FileExistsError):
                    run(demo)
                audit = cli.parse_args(["audit-intraday", "--input", str(path)])
                result = run(audit)
                self.assertTrue(result["matched"])
                self.assertEqual(result["minutes_used"], 105)
                self.assertFalse(result["verified_accuracy"])
                self.assertFalse(result["verified_execution"])
                original = path.read_text(encoding="utf-8")
                for changed in ("98.00000000000000001", "1e-99999999999999999999999"):
                    path.write_text(original.replace('"stop": 98', '"stop": ' + changed))
                    with self.assertRaisesRegex(ValueError, "precision"):
                        run(audit)
                data = json.loads(original)
                data["record"]["label"] = "reversal"
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    run(audit)
                path.write_text('{"format":1,' + original.lstrip()[1:])
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    run(audit)
