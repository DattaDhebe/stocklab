"""Fictional signal windows for the offline order dashboard."""

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stock_pick_lab.order_dashboard import _page
from tests.test_dashboard import _Page
from tests.test_hold_chart import _report


def _example():
    report = _report()
    support = {"signals": 20, "ready": 11, "approved": 2, "unknown_recent": 3,
               "short_history": 5, "nonpositive": 1, "no_fit": 9}
    row = {"complete": True, "last_valued": "2025-04-10", "return_pct": 1.25, "reviews": 7,
           "requests": 0, "review_sales": 0, "sales": {"completed": 6}, "unsupported": 0,
           "ledger_id": "HIDDEN_ACCOUNT"}
    rules = ("original", "all", "weak", "distance", "distance_downside", "rolling", "reviewed")
    accounts = {k: deepcopy(row) for k in rules}
    accounts["rolling"].update(requests=4, review_sales=2)
    cases = {g: {c: {"accounts": deepcopy(accounts), "common": {"through": "2025-04-10"}}
                 for c in ("normal", "doubled")}
             for g in ("costs", "adverse_costs")}
    report["exit_windows"] = {
        "coverage": {"scheduled": 20, "joint": 12, "extra_swing": 5, "immature": 3, "missing": 1,
                     "unscored": 2, "through": "2025-04-10"},
        "rolling": {h: {c: dict(support) for c in ("normal", "doubled")} for h in ("swing", "positional")},
        "accounts": {w: {s: deepcopy(cases) for s in ("joint_swing", "full_swing", "joint_positional")}
                     for w in ("continuous", "restart")},
        "last_reviews": ["HIDDEN_TICKER<script>"],
    }
    return report


def _panel(report, *, error=None):
    check = Mock(return_value=report["exit_windows"], side_effect=error)
    module = SimpleNamespace(checked_windows=check)
    with patch.dict("sys.modules", {"stock_pick_lab.exit_windows": module}), \
            patch("stock_pick_lab.order_dashboard._reservation_chart", return_value=""):
        page = _page(report)
    check.assert_called_once_with(report)
    fragment = page.split('<section class="hold-board exit-windows">', 1)[1].split("</section>", 1)[0]
    return fragment, " ".join(" ".join(_Page(fragment).text).split())


class ExitWindowChartTests(unittest.TestCase):
    def test_coverage_and_approval_reasons_distinguish_empty_dates_from_unknown_outcomes(self):
        html, text = _panel(_example())
        for message in ("What do later swing signals change?", "Synthetic or mixed", "20 scheduled", "12 joint",
                        "5 extra swing", "3 immature", "1 missing", "2 unscored", "2025-04-10", "252 sessions", "126 sessions",
                        "11 ready", "2 approved", "3 unknown", "5 short", "1 nonpositive", "9 without a fit"):
            self.assertIn(message, text)
        self.assertIn("width:25.000000%", html)
        for private in ("HIDDEN", "<article", "<script"):
            self.assertNotIn(private, html)

    def test_paired_swing_return_and_actual_review_sales_across_costs_and_starts(self):
        report = _example()
        paths = report["exit_windows"]["accounts"]
        paths["continuous"]["full_swing"]["costs"]["normal"]["accounts"]["rolling"]["return_pct"] = 2.
        paths["restart"]["full_swing"]["adverse_costs"]["doubled"]["accounts"]["reviewed"]["return_pct"] = -.5
        _, text = _panel(report)
        for message in ("Continuous", "Restart", "Standard stop", "Adverse stop", "Normal costs", "Doubled costs",
                        "Rolling · Swing change +0.75 pp", "Reviewed · Swing change -1.75 pp",
                        "Joint swing +1.25%", "Full swing +2.00% · 4 requests · 2 review sales", "Positional +1.25%"):
            self.assertIn(message, text)

    def test_partial_or_mismatched_accounts_have_no_calendar_effect(self):
        report = _example()
        data = report["exit_windows"]
        data["coverage"].update(through=None)
        for paths in data["accounts"].values():
            for group in paths["full_swing"].values():
                for case in group.values():
                    case["accounts"]["rolling"].update(complete=False, return_pct=99.)
                    case["accounts"]["reviewed"].update(last_valued="2025-04-09", return_pct=3.)
        _, text = _panel(report)
        self.assertIn("Rolling · Swing change Unavailable", text)
        self.assertIn("Reviewed · Swing change Unavailable", text)
        self.assertNotIn("99.00%", text)
        self.assertNotIn("+1.75 pp", text)
        self.assertNotIn("None", text)

    def test_interrupted_valuation_is_distinct_from_the_last_calendar_date(self):
        report = _example()
        paths = report["exit_windows"]["accounts"]["restart"]
        for scope in ("joint_swing", "full_swing"):
            paths[scope]["adverse_costs"]["doubled"]["common"]["through"] = "2025-04-03"
        paths["full_swing"]["adverse_costs"]["doubled"]["accounts"]["all"]["complete"] = False
        _, text = _panel(report)
        self.assertIn("Calendar through 2025-04-10", text)
        self.assertIn("Shared swing close 2025-04-03", text)
        self.assertIn("Request every exit · Swing change Unavailable", text)

    def test_unverified_or_contradictory_counts_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "Changed windows"):
            _panel(_example(), error=ValueError("Changed windows"))
        for key in ("joint", "ready", "approved", "review_sales"):
            report = _example()
            data = report["exit_windows"]
            if key == "joint":
                data["coverage"][key] += 1
            elif key == "review_sales":
                data["accounts"]["continuous"]["joint_swing"]["costs"]["normal"]["accounts"]["original"][key] = 1
            else:
                data["rolling"]["swing"]["normal"][key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                _panel(report)
