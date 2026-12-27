"""Aggregate paired gross-return errors on fictional historical accounts."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from stock_pick_lab.stop_return_metrics import StopSample, stop_review
from tests import test_stop_return_metrics as metrics
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def _study():
    report = _report()
    case, = report["funded"]["scenarios"]
    case["stop_fit"] = deepcopy(case["original"])
    case["order_review"]["stop_fit"] = deepcopy(case["order_review"]["original"])
    report["stop_review"] = stop_review(metrics._report(), schedule=metrics._DATES)
    sample = StopSample()
    metrics._record(sample, ".05", ".04", ".03", ".02", joint=True)
    metrics._record(sample, ".03", ".03", ".03", ".02", active=False)
    metrics._record(sample, ".03", ".04", ".04", None, status="unresolved")
    metrics._record(sample, None, None, None, ".01", positive=False, active=False)
    for name in ("swing", "positional"):
        normal = sample.report() if name == "swing" else StopSample().report()
        report[name] = {"stop_correction": {
            "details": [{"issuer": "HIDDEN_ISSUER"}], "comparison": {
                "overall": {"normal": normal, "doubled": {"private": "HIDDEN_SALE"}},
            },
        }}
    return report


def _sample(report, horizon="swing"):
    return report[horizon]["stop_correction"]["comparison"]["overall"]["normal"]


class StopDashboardTests(unittest.TestCase):
    def render(self, report):
        with TemporaryDirectory() as root:
            original = deepcopy(report)
            path = Path(root) / "review.html"
            write_order_dashboard(report, path)
            self.assertEqual(report, original)
            return path.read_text(encoding="utf-8")

    def test_optional_summary_is_static_and_contains_only_aggregates(self):
        report = _study()
        html = self.render(report)
        del report["stop_review"]
        base = self.render(report)
        self.assertNotIn("Stop distance correction", base)
        self.assertIn("<option>Stop distance</option>", html)
        self.assertEqual(html.split("<script>")[1], base.split("<script>")[1])
        self.assertEqual(html.count("<article"), base.count("<article"))
        for hidden in ("HIDDEN_", "XNAS:007.A", "CITY", "file://", "https://", "stop_fit"):
            self.assertNotIn(hidden, html)
        text = " ".join(_Page(html).text)
        for item in ("Stop distance correction", "16 historical swing checks", "16 passed", "0 failed",
                     "0 unknown", "Met in sample", "do not measure accuracy", "Normal costs", "Swing",
                     "Positional", "squared percentage points", "Original", "Percentage", "Stop distance",
                     "Annual positive", "Joint positive", "Active only", "1 active", "2 paired sales",
                     "No paired sales", "overlap"):
            self.assertIn(item, text)
        # Two completed triples only. Do not count an unresolved sale or an abstention.
        # Mean squared errors are (3²+1²)/2, (2²+1²)/2, (1²+1²)/2 in squared points.
        self.assertIn("<td>5.00</td><td>2.50</td><td>1.00</td>", html)
        self.assertIn("<td>9.00</td><td>4.00</td><td>1.00</td>", html)
        self.assertIn("<td>—</td><td>—</td><td>—</td>", html)

    def test_unchanged_fallback_does_not_claim_an_improvement(self):
        report = _study()
        missing = metrics._report()
        missing.pop("funded")
        report["stop_review"] = stop_review(missing, schedule=metrics._DATES)
        inactive = StopSample()
        metrics._record(inactive, ".01", ".01", ".01", ".01", active=False)
        _sample(report).update(inactive.report())
        html = self.render(report)
        text = " ".join(_Page(html).text)
        for item in ("Insufficient evidence", "8 unknown", "0 active", "warmup", "300 sales", "120",
                     "unchanged"):
            self.assertIn(item, text)
        self.assertNotIn("0 of 0", text)
        self.assertIn("<td>0.00</td><td>0.00</td><td>0.00</td>", html)
        self.assertNotIn("Met in sample", html)

    def test_review_is_not_regraded_from_rounded_aggregate_values(self):
        report = _study()
        failed = metrics._report()
        failed["funded"]["scenarios"][0]["stop_fit_vs_spaced"]["checks"]["higher_net"] = False
        report["stop_review"] = stop_review(failed, schedule=metrics._DATES)
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("15 passed", text)
        self.assertIn("1 failed", text)
        self.assertNotIn("Met in sample", text)

    def test_malformed_or_contradictory_inputs_cannot_be_displayed_as_results(self):
        for alter in (
            lambda r: _sample(r)["all"].update(adjusted=3),
            lambda r: _sample(r)["active"].update(completed=True),
            lambda r: _sample(r)["all"]["original"].update(mse=-1),
            lambda r: _sample(r)["all"]["percentage"].update(mse=float("nan")),
            lambda r: _sample(r)["joint_positive"]["corrected"].update(mse="HIDDEN_ORDER"),
            lambda r: _sample(r, "positional")["all"]["corrected"].update(mse=0),
            lambda r: r["stop_review"].update(status="failed"),
            lambda r: r["stop_review"].update(passed=17),
        ):
            data = _study()
            alter(data)
            with self.subTest(alter=alter), self.assertRaises(ValueError):
                self.render(data)
