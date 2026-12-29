"""Fictional paired exit choices and funded ledgers for the offline dashboard."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.order_dashboard import _page, write_order_dashboard
from stock_pick_lab.validation import _digest, paired_uncertainty
from tests.test_dashboard import _Page
from tests.test_reservation_chart import _case

_HORIZONS = ("swing", "positional")
_FEES = ("normal", "doubled")
_MODELS = ("ordinary", "downside", "distance", "distance_downside")


def _seal(row):
    row["details_id"] = _digest(row["last_reviews"])
    row["review_id"] = _digest({k: v for k, v in row.items() if k not in ("details_id", "review_id", "last_reviews")})


def _report():
    report = _case()
    report["study_id"] = "HIDDEN_STUDY"
    report["cash_reservations"]["comparison_id"] = "HIDDEN_CONTROL"
    policy = {"requests": 6, "better": 3, "worse": 1, "tied": 1, "unknown": 1,
              "different": 0, "changed_better": 0, "changed_worse": 0, "changed_tied": 0, "changed_unknown": 0,
              "net_change_bps": -2.5, "paired": paired_uncertainty([-5., 0.] * 40, [0.] * 80)}
    score = {"dates": 88, "reviews": 97, "unsupported": 12, "unknown": 5, "at_cap": 20, "scored_dates": 80,
             "proposals": 108, "before_review": {"pending": 3, "unallocated": 1, "unfilled": 2,
                                                 "completed": 1, "unresolved": 4, "ineligible": 0},
             "mean_absolute_error_bps": {"zero": 3., "mean": 3.5, "ordinary": 4., "distance": 3.6},
             "policies": {name: deepcopy(policy) for name in _MODELS}}
    score["policies"]["distance"].update(different=2, changed_worse=1, changed_unknown=1)
    annual = {"2025": {"ready": True, "observations": 411, "dates": 129, "span_days": 1222, "fit_id": "HIDDEN_FIT"}}
    base = {"open_at_fifth": 6, "reviews": 5, "unsupported": 0, "ineligible": 1, "requests": 0,
            "review_sales": 0, "blocked_openings": 0, "unresolved": 0, "complete": True,
            "return_pct": 2.5, "max_drawdown_pct": 7.1, "sales": {"wins": 3, "completed": 6},
            "edge_vs_original_pp": 0., "ledger_id": "HIDDEN_ACCOUNT"}
    accounts = {k: deepcopy(base) for k in ("original", "all", "weak", *_MODELS)}
    accounts["all"].update(requests=5, review_sales=4, blocked_openings=2, return_pct=1.3, edge_vs_original_pp=-1.2)
    case = {"accounts": accounts, "benchmark_return_pct": 1.25, "common": None}
    scenarios = {g: {k: deepcopy(case) for k in _FEES} for g in ("costs", "adverse_costs")}
    row = report["hold_review"] = {
        "kind": "hold_review", "method": "fifth-close-v1", "study_id": report["study_id"],
        "context": report["context"], "control_count": 16, "reservation_id": "HIDDEN_CONTROL",
        "currency": "USD", "synthetic": True, "verified_accuracy": False,
        "trading_authority": False, "automatic_promotion": False, "release_before": "2025-01-01",
        "support": {h: {c: deepcopy(annual) for c in _FEES} for h in _HORIZONS},
        "periods": {p: {h: {k: deepcopy(score) for k in _FEES} for h in _HORIZONS}
                    for p in ("released", "withheld", "later")},
        "funded": {w: {h: deepcopy(scenarios) for h in _HORIZONS} for w in ("continuous", "restart")},
        "last_reviews": [{"ticker": "HIDDEN_TICKER<script>", "fit_id": "HIDDEN_FIT"}],
    }
    _seal(row)
    return report


def _panel(report):
    with patch("stock_pick_lab.order_dashboard._reservation_chart", return_value=""):
        page = _page(report)
    assert '<section class="hold-board">' in page
    panel = page.split('<section class="hold-board">')[1].split("</section>")[0]
    return panel, " ".join(" ".join(_Page(panel).text).split())


class HoldingChartTests(unittest.TestCase):
    def test_model_choices_keep_requests_unknowns_and_changed_decisions_separate(self):
        panel, text = _panel(_report())
        for item in ("Should a fifth close change the exit?", "Synthetic or mixed", "No automatic promotion",
                     "Swing · 15 sessions", "Positional · 90 sessions", "Withheld", "Later",
                     "97 reviews", "12 unsupported", "5 unknown", "20 at the cap", "80 scored dates",
                     "108 proposals", "3 pending", "4 unresolved",
                     "6 requests", "3 better", "1 worse", "1 tied", "1 unknown", "2 changed vs Ordinary",
                     "Mean change -2.50 bp", "95% intervals", "411 pairs", "129 dates", "1,222 days"):
            self.assertIn(item, text)
        self.assertIn("width:50.000000%", panel)
        self.assertNotIn("HIDDEN", panel)
        self.assertNotIn("<script", panel)
        self.assertNotIn("<article", panel)

    def test_no_observations_or_model_support_never_implies_a_flat_return(self):
        report = _report()
        row = report["hold_review"]
        for period in row["periods"].values():
            for h, fees in period.items():
                for item in fees.values():
                    count = 3 if h == "positional" else 0
                    item.update(proposals=count + 11, reviews=count, at_cap=0, unsupported=count, unknown=0,
                                scored_dates=0)
        _seal(row)
        _, text = _panel(report)
        self.assertIn("No eligible fifth closes", text)
        self.assertIn("Insufficient training history", text)
        self.assertNotIn("Mean change", text)

    def test_unfinished_original_cannot_imply_a_paired_full_return(self):
        report = _report()
        data = report["hold_review"]
        case = data["funded"]["restart"]["positional"]["adverse_costs"]["doubled"]
        case["accounts"]["original"].update(complete=False, return_pct=None, max_drawdown_pct=None, unresolved=1)
        mark = {"equity": 9796., "realized": -204., "held": 0., "open_positions": 0}
        case["common"] = {"through": "2025-01-07", "accounts": {k: deepcopy(mark) for k in case["accounts"]}}
        case["common"]["accounts"]["original"].update(equity=9798., held=2., open_positions=1)
        for account in case["accounts"].values():
            account["edge_vs_original_pp"] = None
        _seal(data)
        _, text = _panel(report)
        for item in ("Continuous", "Restart", "Adverse stop", "Doubled costs", "Benchmark +1.25%",
                     "5 requests", "4 review sales", "2 blocked openings", "Return Unavailable",
                     "Drawdown 7.10%", "vs original -1.20 pp", "vs original Unavailable",
                     "Common close 2025-01-07", "Realized -204.00", "Unrealized +2.00", "1 open"):
            self.assertIn(item, text)

    def test_changed_receipts_and_inconsistent_counts_do_not_write_html(self):
        with TemporaryDirectory() as root, patch("stock_pick_lab.order_dashboard._reservation_chart", return_value=""):
            target = Path(root) / "review.html"
            for bad in ("digest", "details", "control", "requests", "count", "currency", "authority"):
                report = _report()
                row = report["hold_review"]
                if bad == "digest":
                    row["periods"]["later"]["swing"]["normal"]["dates"] += 1
                elif bad == "details":
                    row["last_reviews"].clear()
                elif bad == "control":
                    report["cash_reservations"]["comparison_id"] = "different"
                else:
                    if bad == "requests":
                        row["periods"]["later"]["swing"]["normal"]["policies"]["ordinary"]["requests"] = 1
                    if bad == "count":
                        row["funded"]["continuous"]["swing"]["costs"]["normal"]["accounts"]["all"]["review_sales"] = 6
                    if bad == "currency":
                        row["currency"] = "GBP"
                    if bad == "authority":
                        row["trading_authority"] = True
                    _seal(row)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    write_order_dashboard(report, target)
                self.assertFalse(target.exists())
