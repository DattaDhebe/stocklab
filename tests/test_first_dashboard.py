"""Compare original profit calls with and without overlapping issuer windows."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_horizon_metrics import estimate_pair, sale
from tests.test_order_dashboard import _report

_TITLE = "Do repeat offers change the result?"


def _sample(outcomes):
    rows = [(estimate_pair(), sale(y, y / 100) if y else {"status": "unresolved"}, None) for y in outcomes]
    return {"original": {"normal": {"all": summarize(rows)}}, "details": [{"issuer": "HIDDEN_ISSUER"}]}


def _study():
    report = _report()
    report["swing"] = dict(_sample((-1, 0, 1, 1)), horizon_sessions=15, first_per_issuer=_sample((-1, 0)))
    report["positional"] = dict(_sample((0,)), horizon_sessions=90, first_per_issuer=_sample(()))
    return report


class FirstDashboardTests(unittest.TestCase):
    def render(self, report):
        before = deepcopy(report)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "review.html"
            write_order_dashboard(report, path)
            html = path.read_text(encoding="utf-8")
        self.assertEqual(report, before)
        self.assertNotIn("HIDDEN_ISSUER", html)
        return html

    def test_measured_advantage_and_bounds_use_only_original_normal_profit_calls(self):
        html = self.render(_study())
        self.assertEqual(html.count(_TITLE), 1)
        block = html.split(_TITLE)[1].split("</section>")[0]
        text = " ".join(" ".join(_Page(block).text).split())
        for phrase in ("Swing · 15 sessions", "Positional · 90 sessions", "Normal costs", "always predicting",
                       "All offers", "First per issuer", "3 scored", "+33.33 pp", "0.00 to +50.00 pp",
                       "1 scored", "-100.00 pp", "1 unresolved", "percentage points"):
            self.assertIn(phrase, text)
        self.assertEqual(block.count('class="issuer-dot"'), 2)
        self.assertEqual(block.count('class="issuer-range"'), 3)
        self.assertEqual(text.count("Unmeasured"), 2)
        self.assertIn("-100.00 to +100.00 pp", text)
        self.assertIn("No predictions", text)

    def test_invalid_scores_and_scope_cannot_enter_the_chart(self):
        report = _study()
        for key, value in (("paired_advantage_pp", "0%></i>"), ("paired_advantage_pp", float("nan")),
                           ("paired_advantage_bounds_pp", [50, 0]), ("paired_advantage_bounds_pp", [-1, 200]),
                           ("scored", True), ("paired_advantage_pp", None)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                bad = deepcopy(report)
                bad["swing"]["original"]["normal"]["all"]["profit_forecast"][key] = value
                self.render(bad)
        report["swing"]["horizon_sessions"] = 90
        with self.assertRaises(ValueError):
            self.render(report)

    def test_no_chart_or_css_in_older_reviews(self):
        html = self.render(_report())
        self.assertNotIn(_TITLE, html)
        self.assertNotIn("issuer-range", html)
