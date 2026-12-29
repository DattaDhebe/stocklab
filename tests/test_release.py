"""Offline release checks using invented records and locally assembled wheel bytes."""

import base64
import hashlib
import json
import stat
import unittest
import warnings
import zipfile
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import __version__, provenance
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import prepare_forecasts
from stock_pick_lab.release import verify_release
from stock_pick_lab.snapshot import _encode, capture
from stock_pick_lab.study import prepare_study
from tests.test_evidence import fixture


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.wheel = self.root / f"stock_pick_lab-{__version__}-py3-none-any.whl"
        self.dist = f"stock_pick_lab-{__version__}.dist-info/"
        self.record = self.root / "capture.json"
        self.plan = self.root / "plan.json"
        data = fixture(count=206)
        path = self.root / "fixture.json"
        path.write_text(json.dumps(data), encoding="utf8")
        panel = load_evidence(path, date.fromisoformat(data["sessions"][-1]["date"])).market()
        self.base = panel.at(199).market()
        capture(panel.at(200).market(), self.record, economic=True)
        prepare_study(self.base, self.plan, 1)
        self.entries = {"stock_pick_lab/" + name + ".py": provenance._read_source(name)
                        for name in provenance._MODULES}
        self.entries[self.dist + "METADATA"] = (
            f"Metadata-Version: 2.4\nName: stock-pick-lab\nVersion: {__version__}\n\n".encode()
        )
        self.entries[self.dist + "WHEEL"] = (
            b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n\n"
        )

    def build(self, *, duplicate=False, symlink=False, stale=False, compression=zipfile.ZIP_DEFLATED):
        record = self.dist + "RECORD"
        rows = []
        with zipfile.ZipFile(self.wheel, "w", compression=compression) as wheel:
            for name, value in self.entries.items():
                sha = base64.urlsafe_b64encode(hashlib.sha256(value).digest()).rstrip(b"=").decode()
                rows.append(f"{name},sha256={sha},{len(value)}\n")
                if symlink and name == "stock_pick_lab/evidence.py":
                    link = zipfile.ZipInfo(name)
                    link.create_system = 3
                    link.external_attr = (stat.S_IFLNK | 0o777) << 16
                    wheel.writestr(link, value)
                else:
                    wheel.writestr(name, value)
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    wheel.writestr("stock_pick_lab/charges.py", b"duplicate")
            wheel.writestr(record, "".join(rows[int(stale):]) + f"{record},,\n")

    def test_complete_package_with_commands_skill_and_license_fits_the_directory(self):
        for path in Path(provenance.__file__).parent.glob("*.py"):
            self.entries[f"stock_pick_lab/{path.name}"] = path.read_bytes()
        for name in ("licenses/LICENSE", "entry_points.txt", "top_level.txt"):
            self.entries[self.dist + name] = b"fixture"
        data = f"stock_pick_lab-{__version__}.data/data/share/stock-pick-lab/skills/stock-pick-lab"
        self.entries[f"{data}/SKILL.md"] = b"fixture"
        self.build()
        self.assertTrue(verify_release(self.record, self.wheel)["record_matches_wheel"])

    def test_normalized_sources_three_supported_records_no_writes_or_execution(self):
        book = self.root / "forecasts"
        prepare_forecasts(self.base, book, 1, "aa" * 32, self.base.as_of, .5)
        self.entries["stock_pick_lab/charges.py"] = (
            self.entries["stock_pick_lab/charges.py"].replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        )
        self.entries["stock_pick_lab/server.py"] = b"raise AssertionError('archive executed')\n"
        self.entries["stock_pick_lab/levels.py"] = b"raise AssertionError('levels executed')\n"
        for name in ("dashboard", "dashboard_chart", "forecast_capacity", "order_dashboard", "paired_dashboard",
                     "ranking_dashboard", "reaction_dashboard"):
            self.entries[f"stock_pick_lab/{name}.py"] = b"raise AssertionError('chart executed')\n"
        self.build()
        originals = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        for path, kind in ((self.record, "economic_snapshot"), (self.plan, "study_plan"),
                           (book / "plan.study.json", "forecast_plan")):
            with (self.subTest(kind=kind),
                  patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError("extract")),
                  patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError("extractall"))):
                report = verify_release(path, self.wheel)
                self.assertEqual(report["record_kind"], kind)
                self.assertTrue(report["record_matches_wheel"])
                self.assertTrue(report["installed_matches_record"])
                self.assertFalse(report["authenticity_verified"])
                self.assertEqual(report["wheel_sha256"], hashlib.sha256(originals[self.wheel]).hexdigest())
                self.assertNotIn(str(self.root), json.dumps(report, allow_nan=False))
        self.assertEqual(originals, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_every_shipped_module_is_accepted_in_a_complete_wheel(self):
        # Test the full file inventory, including views and agent entry points
        # that intentionally do not affect the replay fingerprint.
        for path in Path(provenance.__file__).parent.glob("*.py"):
            self.entries["stock_pick_lab/" + path.name] = path.read_bytes()
        self.build()
        report = verify_release(self.record, self.wheel)
        self.assertTrue(report["record_matches_wheel"])
        self.assertTrue(report["installed_matches_record"])

    def test_changed_minute_evaluator_is_detected_without_execution(self):
        self.entries["stock_pick_lab/intraday.py"] = b"raise AssertionError('minute audit executed')\n"
        self.build()
        self.assertFalse(verify_release(self.record, self.wheel)["record_matches_wheel"])

    def test_stored_earlier_wheel_and_changed_evaluator_are_distinguished(self):
        self.build(compression=zipfile.ZIP_STORED)
        for installed in ("0" * 64, None):
            with patch.object(provenance, "_SOURCE_ID", installed):
                report = verify_release(self.record, self.wheel)
                self.assertTrue(report["record_matches_wheel"])
                self.assertFalse(report["installed_matches_record"])
        self.entries["stock_pick_lab/economics.py"] += b"\n# different evaluator\n"
        self.build()
        report = verify_release(self.record, self.wheel)
        self.assertFalse(report["record_matches_wheel"])
        self.assertTrue(report["installed_matches_record"])

    def test_bad_archive_layouts_and_declared_receipts(self):
        for option in ("duplicate", "symlink", "stale"):
            self.build(**{option: True})
            with self.subTest(option=option), self.assertRaises(ValueError):
                verify_release(self.plan, self.wheel)
        for name in ("stock_pick_lab/evil.py", "stock_pick_lab/../charges.py",
                     "stock_pick_lab//charges.py", "stock_pick_lab/Charges.py",
                     "stock_pick_lab\\charges.py", "/absolute/path", "extra.pth",
                     "stock_pick_lab-0.0.0.dist-info/METADATA"):
            self.entries[name] = b"pass"
            with warnings.catch_warnings():
                # On Windows zipfile converts a backslash in a name to a forward slash.
                warnings.simplefilter("ignore", UserWarning)
                self.build()
            with self.subTest(entry=name), self.assertRaises(ValueError):
                verify_release(self.plan, self.wheel)
            del self.entries[name]
        del self.entries["stock_pick_lab/arithmetic.py"]
        self.build()
        with self.assertRaisesRegex(ValueError, "missing|Missing"):
            verify_release(self.plan, self.wheel)

    def test_invalid_metadata_duplicate_version_and_oversized_entry(self):
        key = self.dist + "METADATA"
        original = self.entries[key]
        for bad in (original.replace(b"stock-pick-lab", b"other-package"),
                    original.replace(__version__.encode(), b"2.0.0"),
                    original.replace(b"\n\n", b"\nVersion: 1.0.0\n\n"), b"a" * 3_000_000):
            self.entries[key] = bad
            self.build()
            with self.assertRaises(ValueError):
                verify_release(self.plan, self.wheel)
        self.entries[key] = original
        self.build()
        bad_name = self.root / "other-0-py3-none-any.whl"
        bad_name.write_bytes(self.wheel.read_bytes())
        with self.assertRaises(ValueError):
            verify_release(self.plan, bad_name)
        self.wheel.write_bytes(self.wheel.read_bytes() + b"unbound")
        with self.assertRaises(ValueError):
            verify_release(self.plan, self.wheel)

    def test_archive_limits_and_local_input_paths_are_checked(self):
        self.build()
        for bound in ("_MAX_ARCHIVE", "_MAX_TOTAL", "_MAX_ENTRY", "_MAX_ENTRIES"):
            with (self.subTest(bound=bound), patch("stock_pick_lab.release." + bound, 8),
                  self.assertRaises(ValueError)):
                verify_release(self.plan, self.wheel)
        with self.assertRaises(ValueError) as failure:
            verify_release(self.root / "missing-private-document.json", self.wheel)
        self.assertNotIn("missing-private-document", str(failure.exception))
        with (patch.object(Path, "open", side_effect=AssertionError("unexpected file read")),
              self.assertRaises(ValueError)):
            verify_release(Path("//server/share/private.json"), self.wheel)

    def test_unpinned_records_bad_digests_mixed_versions_and_duplicate_json(self):
        self.build()
        before = self.record.read_bytes()
        for field in ("outer", "inner", "mixed", "hash"):
            record = json.loads(before)
            if field == "outer":
                del record["implementation"]
            elif field == "inner":
                del record["choices"]["implementation"]
            elif field == "mixed":
                record["choices"]["implementation"]["release"] = "1.0.0"
            else:
                record["record_sha256"] = "f" * 64
            if field != "hash":
                del record["record_sha256"]
                record["record_sha256"] = hashlib.sha256(_encode(record)).hexdigest()
            self.record.write_bytes(_encode(record))
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_release(self.record, self.wheel)
        plan = json.loads(self.plan.read_bytes())
        del plan["implementation"]
        for raw in (_encode(plan), b'{"format":2,' + before.lstrip()[1:], b"not JSON"):
            self.record.write_bytes(raw)
            with self.assertRaises(ValueError):
                verify_release(self.record, self.wheel)
