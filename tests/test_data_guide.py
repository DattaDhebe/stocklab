"""Check the CSV recovery example in docs/data.md against the real CLI."""

import csv
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class DuplicateBarGuideTests(unittest.TestCase):
    def setUp(self):
        guide = (ROOT / "docs" / "data.md").read_text(encoding="utf-8")
        section = guide.split("### Fix a duplicate bar\n", 1)[1]
        section = re.split(r"^#+ ", section, maxsplit=1, flags=re.M)[0]
        early, late = re.findall(r"^```csv\n(.*?)^```$", section, re.M | re.S)
        error, = re.findall(r"^```json\n(.*?)^```$", section, re.M | re.S)
        self.duplicate_error = json.loads(error)

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.first = folder / "early.csv"
        self.second = folder / "late.csv"
        self.clean = folder / "late-clean.csv"
        self.output = folder / "merged.csv"
        self.first.write_text(early, encoding="utf-8")
        self.second.write_text(late, encoding="utf-8")
        header, duplicate, last = late.splitlines(keepends=True)
        self.assertEqual(duplicate, early.splitlines(keepends=True)[-1])
        self.clean.write_text(header + last, encoding="utf-8")

    def collect(self, source, *options, status=0):
        # Only read data from the guide. Never execute commands from Markdown.
        result = subprocess.run(
            [sys.executable, "-m", "stock_pick_lab", "collect", self.first,
             source, "--output", self.output, *options],
            cwd=ROOT, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return json.loads(result.stderr if status else result.stdout)

    def test_recover_then_repeat(self):
        originals = {p: p.read_bytes() for p in (self.first, self.second, self.clean)}
        self.assertEqual(self.collect(self.second, status=2), self.duplicate_error)
        self.assertFalse(self.output.exists())

        self.assertEqual(self.collect(self.clean)["rows"], 3)
        with self.output.open(encoding="utf-8", newline="") as stream:
            dates = [row["date"] for row in csv.DictReader(stream)]
        self.assertEqual(dates, ["2025-01-02", "2025-01-03", "2025-01-06"])
        saved = self.output.read_bytes()

        error = self.collect(self.clean, status=2)["error"]
        self.assertIn(self.output.name, error)
        self.assertIn("--reuse", error)
        self.assertIn("--output", error)
        self.assertEqual(self.output.read_bytes(), saved)

        reused = self.collect(self.clean, "--reuse")
        self.assertEqual((reused["rows"], reused["added"], reused["duplicates"]), (3, 0, 3))
        self.assertEqual(self.output.read_bytes(), saved)
        for path, contents in originals.items():
            self.assertEqual(path.read_bytes(), contents)

    def test_reuse_rejects_overlap_and_revised_volume(self):
        self.collect(self.clean)
        saved = self.output.read_bytes()
        overlap = self.collect(self.second, "--reuse", status=2)
        self.assertEqual(overlap, self.duplicate_error)
        self.assertEqual(self.output.read_bytes(), saved)

        revised = self.clean.with_name("late-revised.csv")
        values, volume = self.clean.read_text(encoding="utf-8").rsplit(",", 1)
        revised.write_text(f"{values},{int(volume) + 1}\n", encoding="utf-8")
        error = self.collect(revised, "--reuse", status=2)["error"]
        self.assertIn("Existing output differs", error)
        self.assertEqual(self.output.read_bytes(), saved)
