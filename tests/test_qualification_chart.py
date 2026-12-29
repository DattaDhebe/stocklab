"""Check an aggregate dashboard with fictional paired choices and funded paths."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stock_pick_lab.order_dashboard import _page, write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_reservation_chart import _case
from tests.test_two_stage_dashboard import _example

_RULES = ("largest", "fresh", "relative", "history")


def _report():
    report = _case()
    original = report.pop("cash_reservations")
    funded = {}
    for name in ("continuous", "restart"):
        window = funded[name] = original["windows"][name]
        for cost in window["costs"].values():
            sample = cost["accounts"]["largest"]
            cost["accounts"] = {k: deepcopy(sample) for k in _RULES}
        window["adverse_costs"] = deepcopy(window["costs"])
    funded["restart"]["adverse_costs"]["doubled"]["accounts"]["history"].update(return_pct=-5.67)
    pick = {"selected": 8, "repeats": 4, "completed": 4, "unfilled": 2, "unknown": 2,
            "wins": 3, "net_on_known": 3.25, "win_rate_pct": 75.}
    pair = {"different": 5, "better": 2, "worse": 1, "tied": 1, "unknown": 1,
            "net_difference": 10., "without_best_date": -2.}
    cost = {"rules": {k: deepcopy(pick) for k in _RULES},
            "comparisons": {k: deepcopy(pair) for k in _RULES[:-1]}}
    period = {"scheduled_dates": 11, "comparison_dates": 9, "competing_dates": 6,
              "qualifiers": 20, "repeats": 12, "costs": {"normal": cost, "doubled": deepcopy(cost)}}
    report["qualification_history"] = {
        "kind": "qualification_history", "challenger": "participation", "currency": "USD",
        "verified_accuracy": False, "synthetic": True, "funded": funded,
        "periods": {k: deepcopy(period) for k in ("released", "later", "withheld")},
        "details": ["HIDDEN_DETAIL<script>"], "comparison_id": "HIDDEN_ID",
    }
    return report


def _check(mock):
    return patch.dict("sys.modules", {"stock_pick_lab.qualification_history": SimpleNamespace(checked_history=mock)})


def _chart(report):
    checked = Mock(return_value=report["qualification_history"])
    with _check(checked):
        output = _page(report)
    checked.assert_called_once_with(report)
    fragment = output.split('<section class="qualification-board">', 1)[1].split("</section>", 1)[0]
    return fragment, " ".join(" ".join(_Page(fragment).text).split())


class QualificationChartTests(unittest.TestCase):
    def test_compares_changed_dates_against_three_controls_without_revealing_records(self):
        report = _report()
        fragment, text = _chart(report)
        self.assertNotRegex(fragment, r"HIDDEN|<article|<a |<img|<script|https?:")
        for label in ("Does issuer history change the pick?", "Participation", "Synthetic", "USD", "Released",
                      "Withheld", "Later", "9 of 11 dates", "6 competing", "20 qualifiers", "12 repeats",
                      "History vs Relative", "History vs Largest", "History vs Fresh", "5 different",
                      "Better 2", "Worse 1", "Tied 1", "Unknown 1", "Known difference +10.00",
                      "Without best date -2.00", "Normal costs", "Doubled costs", "8 selected", "4 repeats",
                      "3 wins", "4 completed", "2 unfilled", "2 unknown", "75.00%", "Known net +3.25",
                      "Continuous", "Restart", "Standard stop", "Adverse stop", "-5.67%", "overlap"):
            self.assertIn(label, text)
        self.assertIn('aria-hidden="true"', fragment)
        self.assertIn('width:40.000000%', fragment)
        del report["qualification_history"]
        self.assertNotIn("qualification-board", _page(report))

    def test_missing_pairs_and_incomplete_accounts_are_distinct_from_measured_zero(self):
        report = _report()
        study = report["qualification_history"]
        for name, pair in study["periods"]["later"]["costs"]["normal"]["comparisons"].items():
            pair.update(different=int(name == "relative"), unknown=int(name == "relative"), better=0, worse=0,
                        tied=0, net_difference=None, without_best_date=None)
        account = study["funded"]["continuous"]["costs"]["normal"]["accounts"]["fresh"]
        account.update(complete=False, unresolved=1, return_pct=None, max_drawdown_pct=None)
        study["periods"]["released"]["costs"]["doubled"]["comparisons"]["relative"]["net_difference"] = 0.
        _, text = _chart(report)
        for label in ("No changed choices", "Known difference Unavailable", "Without best date Unavailable",
                      "Known difference 0.00", "Return Unavailable", "1 unresolved"):
            self.assertIn(label, text)

    def test_two_stage_with_no_comparable_restart_does_not_display_simulated_returns(self):
        report = _example()
        history = report["qualification_history"] = _report()["qualification_history"]
        history.update(challenger="two_stage", synthetic=False)
        window = history["funded"]["restart"]
        window.update(comparison_dates=0, competing_dates=0, warmup_dates=window["scheduled_dates"])
        for group in ("costs", "adverse_costs"):
            for case in window[group].values():
                for account in case["accounts"].values():
                    account.update(considered=0, return_pct=0.)
                    account["sales"]["completed"] = 0
        _, text = _chart(report)
        self.assertIn("Two-stage", text)
        self.assertIn("Unverified inputs", text)
        restart = text.split("Restart · Funded accounts")[1]
        self.assertIn("No comparison dates", restart)
        self.assertNotIn("Return 0.00%", restart)

    def test_short_history_retains_coverage_without_inventing_winners(self):
        report = _report()
        study = report["qualification_history"]
        for period in study["periods"].values():
            period.update(comparison_dates=0, competing_dates=0, qualifiers=0, repeats=0)
        _, text = _chart(report)
        self.assertIn("0 of 11 dates", text)
        self.assertIn("No comparable decisions", text)
        self.assertNotIn("Known difference", text)

    def test_history_coverage_and_common_close_separate_partial_accounts_from_sales(self):
        report = _report()
        data = report["qualification_history"]
        period = data["periods"]["released"]
        period.update(warmup_dates=0, missing_dates=1, unscored_dates=1, outside_calendar_dates=0)
        period["costs"]["normal"]["rules"]["history"]["wilson_95_pct"] = [30.0642, 95.4413]
        sample = {"history": {"vs_relative": {"total": -13.7}, "realized": -10., "held": 7.5,
                              "open_positions": 2}}
        scenario = {"normal": sample, "doubled": sample}
        common = {"through": "2024-01-05", "costs": scenario, "adverse_costs": scenario}
        window = data["funded"]["continuous"]
        window["common"] = {"all": common, "without_fresh": None}
        window["costs"]["normal"]["accounts"]["history"].update(complete=False, unresolved=1)
        _, text = _chart(report)
        for label in ("1 missing", "1 unscored", "95% Wilson interval 30.06% to 95.44%",
                      "Common close 2024-01-05", "History vs Relative -13.70", "2 open",
                      "Realized -10.00", "Unrealized +7.50", "Return Unavailable"):
            self.assertIn(label, text)

    def test_rejected_receipt_or_invalid_counts_prevent_output(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "study.html"
            with _check(Mock(side_effect=ValueError("changed history"))), self.assertRaises(ValueError):
                write_order_dashboard(_report(), path)
            self.assertFalse(path.exists())
            for key, value in (("currency", "GBP"), ("challenger", "two_stage"), ("verified_accuracy", True),
                               ("kind", "other"), ("synthetic", "yes"), ("bad_pair", True)):
                report = _report()
                row = report["qualification_history"]
                if key == "bad_pair":
                    row["periods"]["later"]["costs"]["normal"]["comparisons"]["relative"]["unknown"] = 3
                else:
                    row[key] = value
                with self.subTest(field=key), _check(Mock(return_value=row)), self.assertRaises(ValueError):
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())
