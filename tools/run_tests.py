"""Run a complete unittest discovery in disjoint, process-isolated module groups."""

import argparse
import sys
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from io import StringIO
from multiprocessing import get_context
from pathlib import Path
from time import monotonic


def _cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _cases(test)
        else:
            yield test


def _discover():
    loader = unittest.TestLoader()
    suite = loader.discover("tests", top_level_dir=".")
    if loader.errors:
        raise ValueError("\n".join(loader.errors))
    expected, sizes = Counter(), Counter()
    for test in _cases(suite):
        name = test.id()
        if name in expected:
            raise ValueError(f"Duplicate test ID: {name}")
        expected[name] += 1
        sizes[type(test).__module__] += 1
    # Discovery silently ignores non-package directories and some file names.
    sources = set(Path("tests").rglob("test*.py"))
    collected = {Path(*name.split(".")).with_suffix(".py") for name in sizes}
    if sources != collected:
        raise ValueError("Test files differ from discovery: " + ", ".join(sorted(map(str, sources ^ collected))))
    if not expected:
        raise ValueError("No tests discovered")
    return expected, sizes


def _partition(sizes, jobs):
    """Keep fixtures together and assign the largest remaining module to the lightest group."""
    groups = [[] for _ in range(min(jobs, len(sizes)))]
    loads = [0] * len(groups)
    for name in sorted(sizes, key=lambda key: (-sizes[key], key)):
        target = min(range(len(groups)), key=loads.__getitem__)
        groups[target].append(name)
        loads[target] += sizes[name]
    return groups


class _Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = []

    def startTest(self, test):
        super().startTest(test)
        self.started.append(test.id())


def _run_group(names):
    # Pass module names through the process pool, avoiding shell command limits.
    suite = unittest.TestLoader().loadTestsFromNames(names)
    stream = StringIO()
    # Capture the runner's report only. MCP subprocesses inherit real stream descriptors.
    result = unittest.TextTestRunner(stream=stream, verbosity=0, resultclass=_Result).run(suite)
    skipped = [(test.id(), reason) for test, reason in result.skipped]
    return result.started, skipped, "" if result.wasSuccessful() else stream.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=1, help="Maximum worker processes (default 1)")
    parser.add_argument("--strict", action="store_true", help="Fail when any test is skipped")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    start = monotonic()
    try:
        expected, sizes = _discover()
    except (ImportError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    groups = _partition(sizes, args.jobs)
    actual = Counter()
    skipped = 0
    failed = False
    with ProcessPoolExecutor(max_workers=len(groups), mp_context=get_context("spawn")) as workers:
        for started, omissions, errors in workers.map(_run_group, groups):
            actual.update(started)
            skipped += len(omissions)
            for name, reason in omissions:
                print(f"SKIP {name}: {reason}", file=sys.stderr)
            if errors:
                print(errors, file=sys.stderr)
                failed = True
    for label, difference in (("Missing", expected - actual), ("Unexpected or repeated", actual - expected)):
        if difference:
            print(f"{label} tests: {', '.join(sorted(difference))}", file=sys.stderr)
            failed = True
    failed |= args.strict and skipped > 0
    print(f"{'FAILED' if failed else 'OK'}  {actual.total()} tests, {skipped} skipped, "
          f"{len(sizes)} modules, {len(groups)} workers, {monotonic() - start:.1f}s")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
