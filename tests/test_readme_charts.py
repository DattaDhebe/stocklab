"""Keep the animated fictional replay and the accessible results in sync."""

import json
import sys
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import readme_charts as charts

OPEN = '<script id="replay-data" type="application/json">'
CLOSE = "</script>"


class ReplayDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = charts.runs()

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.readme = self.root / "README.md"
        self.html = self.root / "docs" / "replay.html"
        self.html.parent.mkdir()
        self.readme.write_bytes(f"# Demo\r\n{charts.START}\r\nold\r\n{charts.END}\r\nEnd\r\n".encode())
        self.html.write_bytes(f"<main>Demo</main>\r\n{OPEN}{{}}{CLOSE}\r\n<script>play()</script>".encode())

    def command(self, flag, data=None):
        with (patch.object(charts, "ROOT", self.root), patch.object(sys, "argv", ["readme_charts", flag]),
              patch.object(charts, "runs", return_value=self.data if data is None else data),
              redirect_stdout(StringIO())):
            charts.main()

    def test_eight_cases_share_the_complete_dates_and_match_the_table(self):
        self.command("--write")
        self.command("--check")
        html = self.html.read_bytes().decode()
        payload = html.split(OPEN)[1].split(CLOSE)[0]
        self.assertEqual(html.replace(payload, "{}"), f"<main>Demo</main>\r\n{OPEN}{{}}{CLOSE}\r\n<script>play()</script>")
        replay = json.loads(payload)
        self.assertEqual(json.dumps(replay, separators=(",", ":"), allow_nan=False), payload)
        self.assertEqual(set(replay), {"dates", "markets"})
        self.assertEqual(list(replay["markets"]), ["us", "uk", "japan", "india"])
        dates = replay["dates"]
        self.assertEqual(dates, sorted(set(dates)))
        self.assertEqual((len(dates), dates[0], dates[-1]), (51, "2025-01-15", "2025-12-31"))
        table = self.readme.read_bytes().decode()
        self.assertTrue(table.startswith("# Demo\r\n") and table.endswith("\r\nEnd\r\n"))
        self.assertIn("| United States | 20 bp | +13.97% | +11.69% | −2.01% | 57 / 96 | 5.17% |", table)
        self.assertEqual(replay["markets"]["us"]["normal"]["top"][-1], 13.968761)
        for market in replay["markets"].values():
            for key, bp in (("normal", 20), ("doubled", 40)):
                case = market[key]
                self.assertEqual(set(case), {"top", "pool", "index", "wins", "fills", "drawdown"})
                for series in ("top", "pool", "index"):
                    self.assertEqual(len(case[series]), len(dates))
                    self.assertEqual(case[series][0], 0)
                    self.assertTrue(all(map(isfinite, case[series])))
                values = " | ".join(f"{case[k][-1]:+.2f}%" for k in ("top", "pool", "index")).replace("-", "−")
                self.assertIn(f"| {market['name']} | {bp} bp | {values} | {case['wins']} / {case['fills']} "
                              f"| {case['drawdown']:.2f}% |", table)

    def test_check_rejects_stale_files_without_overwriting_them(self):
        self.command("--write")
        for path, old, new in ((self.html, b'"wins":57', b'"wins":58'), (self.readme, b"13.97%", b"17.97%")):
            stale = path.read_bytes().replace(old, new)
            path.write_bytes(stale)
            with self.assertRaisesRegex(SystemExit, path.name):
                self.command("--check")
            self.assertEqual(path.read_bytes(), stale)
            self.command("--write")
            self.command("--check")

    def test_invalid_boundaries_do_not_replace_the_rest_of_the_page(self):
        for text in (OPEN + OPEN + CLOSE, OPEN + "{}<script>play()</script>", "<script>play()</script>"):
            self.html.write_bytes(text.encode())
            before = self.readme.read_bytes()
            with self.assertRaises(ValueError):
                self.command("--write")
            self.assertEqual(self.readme.read_bytes(), before)
            self.assertEqual(self.html.read_bytes(), text.encode())

    def test_embedded_json_escapes_tags_and_rejects_non_finite_returns(self):
        data = deepcopy(self.data)
        data["markets"]["us"]["name"] = "<demo></script>"
        self.command("--write", data)
        payload = self.html.read_text(encoding="utf8").split(OPEN)[1].split(CLOSE)[0]
        self.assertNotRegex(payload, "[<>]")
        self.assertEqual(json.loads(payload), data)
        data["markets"]["us"]["doubled"]["top"][2] = float("nan")
        with self.assertRaises(ValueError):
            self.command("--write", data)

    def test_only_aligned_complete_compounded_paths_can_be_published(self):
        case = {"start": "2025-02-03", "dates": ["2025-02-10", "2025-02-17"], "cost_label": "20 bp round trip",
                "summary": {"unresolved": 0, "complete_windows": 2, "matched_windows": 2,
                            "wins": 1, "completed": 2, "max_drawdown_pct": 10},
                "pairs": {"eligible_pool": {"matched_windows": 2}},
                "returns": {k: [.1, -.1] for k in ("top_3", "eligible_pool", "benchmark")},
                "books": {k: {"total_return_pct": -1} for k in ("top_3", "eligible_pool", "benchmark")}}
        _, result = charts._scenario(case, 20)
        self.assertEqual(result["top"], [0, 10, -1])
        for field in ("cost", "coverage", "matched", "gap", "infinite", "total"):
            changed = deepcopy(case)
            if field == "cost":
                changed["cost_label"] = "40 bp round trip"
            elif field == "coverage":
                changed["summary"]["unresolved"] = 1
            elif field == "matched":
                changed["pairs"]["eligible_pool"]["matched_windows"] = 1
            elif field == "gap":
                changed["returns"]["benchmark"][1] = None
            elif field == "infinite":
                changed["returns"]["top_3"][0] = float("inf")
            else:
                changed["books"]["top_3"]["total_return_pct"] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                charts._scenario(changed, 20)
        doubled = dict(case, cost_label="40 bp round trip", start="2025-02-04")
        with (patch.object(charts, "_simulate", return_value={"normal": case, "doubled": doubled}),
              self.assertRaisesRegex(ValueError, "align")):
            charts.runs()
