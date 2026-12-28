"""The standalone two-stage chart needs no separate venue panel."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.order_dashboard import _page, write_order_dashboard
from tests import test_horizon_replay
from tests.test_cash_breakdown import _orders
from tests.test_cash_dashboard import _comparison
from tests.test_cash_metrics import DAY, order, sample
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def _example():
    report = _report()
    review = report["two_stage_cash"] = _comparison()
    review.pop("participation")
    review["method"] = "two-stage-cash-v1"
    normal, doubled, empty = (CashMetrics("two_stage") for _ in range(3))
    normal.add(DAY, _orders(sample(), "two_stage"), None)
    doubled.add(DAY, _orders([order(net=1, direct=20, participation=0),
                              order("B", 2, -1, -30, 1), order("C", 3, 5, 35, 5)], "two_stage"), None)
    for name in ("swing", "positional"):
        pending = name == "positional"
        review[name]["released"].update(normal=normal.report(pending), doubled=doubled.report(pending))
        review[name]["later"].update(normal=empty.report(), doubled=empty.report())
    return report


def _chart(page):
    return page.split('<section class="two-stage-cash">', 1)[1].split("</section>", 1)[0]


class TwoStageDashboardTests(unittest.TestCase):
    def test_chart_uses_the_correct_model_and_only_the_parent_synthetic_label(self):
        report = _example()
        report["context"]["data_kind"] = "synthetic_or_mixed"
        rendered = _page(report)
        self.assertIn('<section class="two-stage-cash">', rendered)
        self.assertIn('.two-stage-cash th[scope="row"]{grid-column:1/-1', rendered)
        self.assertNotIn("participation-cash", rendered)
        chart = _chart(rendered)
        self.assertNotRegex(chart, r"(?i)participation|HIDDEN_|<script|https?:|url\(")
        page = _Page(chart)
        self.assertEqual(sum(a.get("scope") == "row" for _, a in page.tags), 8)
        text = " ".join(" ".join(page.text).split())
        for label in ("Two-stage versus direct", "purchase probability", "net cash", "Synthetic inputs",
                      "USD", "15 sessions", "90 sessions", "Normal costs", "Doubled costs", "Date RMSE",
                      "Released", "Later", "Insufficient evidence", "Incomplete", "Unavailable", "+5.00"):
            self.assertIn(label, text)
        failed = next(row for row in chart.split("</tr>") if "-2.00" in row)
        for label in ("Lower", "No gain", "Failed"):
            self.assertIn(label, failed)
        report["context"]["data_kind"] = "user_supplied_unverified"
        self.assertNotIn("Synthetic", _chart(_page(report)))

    def test_mixed_or_unsafe_model_identity_rejected_before_file_creation(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "comparison.html"
            for problem in ("both", "panel", "method", "missing", "extra", "numeric", "label"):
                report = _example()
                review = report["two_stage_cash"]
                models = review["swing"]["released"]["normal"]["top_3"]["models"]
                if problem == "both":
                    report["participation_cash"] = _comparison()
                elif problem == "panel":
                    review["participation"] = {"synthetic": True}
                elif problem == "method":
                    review["method"] = "participation-cash-v1"
                elif problem == "missing":
                    models["participation"] = models.pop("two_stage")
                elif problem == "extra":
                    models["participation"] = models["two_stage"]
                elif problem == "numeric":
                    models["two_stage"]["date_rmse"] = "<img>"
                else:
                    review["currency"] = "<script>"
                with self.subTest(problem=problem), self.assertRaises(ValueError):
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())

    def test_slot_replay_generates_an_unscored_standalone_chart_without_a_panel(self):
        case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create("slot-replay")
        path = case.root / "two stage.html"
        result = case.replay("--two-stage-cash", "--cash-from", case.demo["first_signal"],
                             "--release-before", "2025-12-25", "--funded-horizons",
                             "--order-dashboard", str(path))
        chart = _chart(path.read_text(encoding="utf8"))
        self.assertIn("Insufficient evidence", chart)
        self.assertIn("0 scored", chart)
        self.assertIn("Synthetic inputs", chart)
        self.assertNotIn("Met in sample", chart)
        self.assertNotIn(result["two_stage_cash"]["review_id"], chart)
        self.assertNotIn("participation", chart.lower())
