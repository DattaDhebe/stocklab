"""Standalone participation comparisons on the offline funded dashboard."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.cash_metrics import CashMetrics
from stock_pick_lab.order_dashboard import _page, write_order_dashboard
from tests import test_horizon_replay
from tests.test_cash_metrics import DAY, order, sample
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def _comparison():
    winning, losing = CashMetrics(), CashMetrics()
    winning.add(DAY, sample(), None)
    losing.add(DAY, [order(net=1, direct=20, participation=0),
                     order("B", 2, -1, -30, 1), order("C", 3, 5, 35, 5)], None)
    empty = {"scheduled_dates": 0, "states": {}, "normal": CashMetrics().report(),
             "doubled": CashMetrics().report()}
    swing = {"scheduled_dates": 1, "states": {"mature": 1},
             "normal": winning.report(), "doubled": losing.report()}
    pending = {"scheduled_dates": 2, "states": {"pending": 1, "mature": 1},
               "normal": winning.report(True), "doubled": losing.report(True)}
    return {
        "method": "participation-cash-v1", "currency": "USD", "cash_from": "2020-01-01", "release_before": "2020-12-31",
        "participation": {"source_id": "HIDDEN_SOURCE", "synthetic": True}, "review_id": "HIDDEN_DIGEST",
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "trading_authority": False, "shared_capital": False,
        "swing": {"status": "failed", "horizon_sessions": 15, "released": swing, "later": empty,
                  "details": [{"ticker": "HIDDEN_TICKER<script>"}]},
        "positional": {"status": "insufficient_evidence", "horizon_sessions": 90,
                       "released": pending, "later": deepcopy(empty)},
    }


def _panel(page):
    return page.split('<section class="participation-cash">', 1)[1].split("</section>", 1)[0]


class CashDashboardTests(unittest.TestCase):
    def test_narrow_screen_preserves_signal_dates_and_labels_for_each_value(self):
        report = _report()
        report["participation_cash"] = _comparison()
        rendered = _page(report)
        self.assertIn('.participation-cash th[scope="row"]{grid-column:1/-1', rendered)
        for label in ("Date RMSE", "Cash / date", "Checks"):
            self.assertIn(f'content:"{label}"', rendered)

    def test_top_three_error_and_cash_can_disagree_without_exposing_orders(self):
        report = _report()
        self.assertNotIn("participation-cash", _page(report))
        report["participation_cash"] = review = _comparison()
        review["swing"]["released"]["normal"]["full_pool"] = {"orders": "HIDDEN_POOL"}
        rendered = _page(report)
        self.assertIn('<section class="participation-cash">', rendered)
        fragment = _panel(rendered)
        self.assertNotRegex(fragment, r"HIDDEN|https?:|<script|<img|@import|url\(")
        parsed = _Page(fragment)
        self.assertEqual(sum(t == "caption" for t, _ in parsed.tags), 2)
        self.assertEqual(sum(a.get("scope") == "row" for _, a in parsed.tags), 8)
        self.assertTrue(all(a.get("scope") in ("col", "row") for t, a in parsed.tags if t == "th"))
        text = " ".join(" ".join(parsed.text).split())
        for label in ("Standalone historical", "USD", "Synthetic panel", "15 sessions", "90 sessions", "Failed", "Incomplete",
                      "Insufficient evidence", "Met in sample", "Date RMSE", "Paired cash", "Unavailable",
                      "Released", "Later", "Normal costs", "Doubled costs", "+5.00", "-2.00", "1/2 mature"):
            self.assertIn(label, text)
        failed = next(row for row in fragment.split("</tr>") if "-2.00" in row)
        for label in ("Lower", "No gain", "Failed"):
            self.assertIn(label, failed)
        self.assertIn('aria-hidden="true"', fragment)

    def test_unsafe_or_inconsistent_reports_never_create_a_dashboard(self):
        report = _report()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cash.html"
            for field, bad in (
                ("currency", "EUR"), ("currency", "<script>"), ("cash_from", "2020-01-01<script>"),
                ("participation.synthetic", "yes"), ("swing.released.normal.top_3.missing_forecast", 1),
                ("shared_capital", True), ("verified_accuracy", 0), ("swing.status", "met_in_sample"),
                ("swing.horizon_sessions", 90), ("swing.later.normal.dates", True),
                ("swing.released.normal.checks.lower_date_rmse.direct", 1),
                ("swing.released.normal.top_3.models.direct.date_rmse", -1),
                ("swing.released.normal.top_3.models.participation.date_rmse", float("nan")),
                ("swing.released.doubled.difference.cash_per_date", "<img>"),
                ("swing.released.doubled.passed", True), ("swing.released.doubled.checks.positive_difference", True),
                ("positional.released.normal.incomplete", False),
                ("positional.released.normal.difference.cash_per_date", 5),
                ("positional.later.normal.top_3.scored_dates", 1), ("positional.later.doubled", None),
            ):
                row = report["participation_cash"] = _comparison()
                *keys, last = field.split(".")
                for key in keys:
                    row = row[key]
                row[last] = bad
                with self.subTest(field=field), self.assertRaises(ValueError):
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())

    def test_participation_demo_is_historical_and_unscored(self):
        case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create("participation")
        demo = case.demo
        path = case.root / "historical.html"
        result = case.replay("--participation-panel", demo["participation_panel"], "--cash-from", demo["cash_from"],
                             "--release-before", demo["release_before"], "--funded-horizons",
                             "--order-dashboard", str(path))
        panel = _panel(path.read_text(encoding="utf8"))
        self.assertIn("Insufficient evidence", panel)
        self.assertIn("0 scored", panel)
        self.assertNotIn("Met in sample", panel)
        self.assertNotIn(result["participation_cash"]["participation"]["source_id"], panel)
        self.assertNotIn(result["participation_cash"]["review_id"], panel)
