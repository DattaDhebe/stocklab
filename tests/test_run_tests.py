"""Exercise discovery and spawned workers in small, isolated test packages."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.run_tests import _partition

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = """
import unittest

class Sample(unittest.TestCase):
    def test_one(self):
        pass
"""


class RunnerTests(unittest.TestCase):
    def run_example(self, files, *options):
        with TemporaryDirectory() as work:
            root = Path(work, "tests")
            root.mkdir()
            (root / "__init__.py").touch()
            for name, source in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-m", "tools.run_tests", "--jobs", "4", *options],
                cwd=work, env={**os.environ, "PYTHONPATH": str(ROOT)},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45, check=False,
            )
        return result.returncode, result.stdout

    def test_deterministic_nonempty_disjoint_module_groups(self):
        sizes = {"tests.test_d": 2, "tests.test_c": 3, "tests.test_a": 5, "tests.test_b": 2}
        groups = _partition(sizes, 2)
        self.assertEqual(groups, _partition(dict(reversed(sizes.items())), 2))
        self.assertEqual(len(groups), 2)
        self.assertCountEqual([name for group in groups for name in group], sizes.keys())
        self.assertEqual(len(_partition(sizes, 9)), len(sizes))

    def test_package_imports_and_fixtures_survive_parallel_execution(self):
        first = SAMPLE + """
    def test_two(self):
        self.assertEqual(__name__, 'tests.test_alpha')

    @classmethod
    def setUpClass(cls):
        cls.ran = 0

    def setUp(self):
        type(self).ran += 1

    @classmethod
    def tearDownClass(cls):
        assert cls.ran == 2
"""
        code, text = self.run_example({"test_alpha.py": first, "test_beta.py": SAMPLE}, "--strict")
        self.assertEqual(code, 0, text)
        self.assertIn("3 tests", text)
        self.assertIn("2 workers", text)

    def test_empty_omitted_duplicate_and_broken_collections_fail(self):
        for files, message in (
            ({}, "No tests"),
            ({"test_ok.py": SAMPLE, "test_empty.py": ""}, "test_empty.py"),
            ({"test_ok.py": SAMPLE, "nested/test_hidden.py": SAMPLE}, "test_hidden.py"),
            ({"test_alias.py": SAMPLE + "\nAlias = Sample\n"}, "Duplicate"),
            ({"test_import.py": "raise RuntimeError('failed import')"}, "failed import"),
        ):
            with self.subTest(message=message):
                code, text = self.run_example(files)
                self.assertNotEqual(code, 0, text)
                self.assertIn(message, text)

    def test_skips_are_named_and_strict_mode_fails(self):
        skipped = {"test_optional.py": SAMPLE.replace("pass", "self.skipTest('optional feature')")}
        for flags in ((), ("--strict",)):
            code, text = self.run_example(skipped, *flags)
            self.assertEqual(code, 1 if flags else 0, text)
            self.assertIn("tests.test_optional.Sample.test_one", text)
            self.assertIn("optional feature", text)

    def test_runtime_failures_retain_tracebacks(self):
        code, text = self.run_example({"test_bad.py": SAMPLE.replace("pass", "self.fail('regression')")})
        self.assertNotEqual(code, 0)
        self.assertIn("Traceback", text)
        self.assertIn("regression", text)

    def test_worker_preserves_standard_streams_for_child_processes(self):
        source = SAMPLE.replace("pass", """
        import subprocess, sys
        subprocess.run([sys.executable, '-c', 'pass'], stderr=sys.stderr, check=True)
""")
        code, text = self.run_example({"test_child.py": source}, "--strict")
        self.assertEqual(code, 0, text)

    def test_duplicate_start_cannot_replace_an_unexecuted_test(self):
        broken = SAMPLE + """
    def test_two(self):
        pass

class WrongSuite(unittest.TestSuite):
    def run(self, result, debug=False):
        Sample('test_one')(result)
        Sample('test_one')(result)
        return result

def load_tests(loader, tests, pattern):
    return WrongSuite(tests)
"""
        code, text = self.run_example({"test_swapped.py": broken})
        self.assertNotEqual(code, 0, text)
        self.assertIn("tests.test_swapped.Sample.test_one", text)
        self.assertIn("tests.test_swapped.Sample.test_two", text)

    def test_invalid_job_count_is_rejected(self):
        code, text = self.run_example({"test_ok.py": SAMPLE}, "--jobs", "0")
        self.assertNotEqual(code, 0, text)
        self.assertIn("--jobs", text)
