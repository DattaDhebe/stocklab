"""Compare simulated shared accounts on fixed dates without exposing individual orders."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stock_pick_lab.order_dashboard import _page, write_order_dashboard
from stock_pick_lab.validation import paired_uncertainty
from tests import test_horizon_replay
from tests.test_cash_dashboard import _comparison
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report

_POLICIES = ("direct", "swing", "positional", "largest", "swing_first", "positional_first",
             "per_session", "veto", "switch", "return_switch")


def _case():
    report = _report()
    report["participation_cash"] = _comparison()
    account = {
        "complete": True, "considered": 3, "reserved": 2, "unfilled": 1, "open_positions": 0,
        "pending_orders": 0, "unresolved": 0, "return_pct": 4., "max_drawdown_pct": 1.,
        "excess_vs_benchmark_pp": 2., "turnover_pct": 41., "mean_exposure_pct": 7.,
        "sales": {"completed": 1, "wins": 1, "net_win_rate_pct": 100., "mean_net_pnl": 400., "profit_factor": None},
        "chosen": {"swing": 2, "positional": 1}, "ticker": "HIDDEN_LISTING",
    }
    normal = {"benchmark_return_pct": 2., "accounts": {k: deepcopy(account) for k in _POLICIES}}
    normal["accounts"]["swing"].update(return_pct=8., edge_vs_largest_pp=4., excess_vs_benchmark_pp=6.)
    stress = deepcopy(normal)
    stress["accounts"]["largest"].update(return_pct=-2., max_drawdown_pct=3., excess_vs_benchmark_pp=-4.)
    window = {"start": "2023-01-04", "due": "2024-01-10", "scheduled_dates": 101, "warmup_dates": 90,
              "comparison_dates": 11, "withheld_dates": 0, "missing_dates": 0, "unscored_dates": 0,
              "competing_dates": 2, "costs": {"normal": normal, "doubled": stress}}
    windows = {name: deepcopy(window) for name in ("continuous", "paused", "restart")}
    windows["paused"].update(withheld_dates=3, comparison_dates=8)
    windows["continuous"]["adverse_costs"] = deepcopy(window["costs"])
    report["cash_reservations"] = {
        "currency": "USD", "challenger": "participation", "initial_capital": 10000.,
        "verified_accuracy": False, "windows": windows, "details": ["HIDDEN_INPUT<script>"],
    }
    return report


def _checked(mock):
    return patch.dict("sys.modules", {"stock_pick_lab.cash_reservations": SimpleNamespace(checked_reservations=mock)})


def _chart(report):
    checked = Mock(return_value=report["cash_reservations"])
    with _checked(checked):
        page = _page(report)
    checked.assert_called_once_with(report)
    panel = page.split('<section class="reservation-board">', 1)[1].split("</section>", 1)[0]
    return panel, " ".join(" ".join(_Page(panel).text).split())


class ReservationChartTests(unittest.TestCase):
    def test_later_results_separate_changed_feedback_from_carried_positions(self):
        report = _case()
        r = report["cash_reservations"]
        pair = {"score_changes": {"swing": 2, "positional": 0},
                "rules": {k: {"choice_changes": 1, "reason_changes": 2}
                          for k in ("veto", "switch", "return_switch")}}
        r["boundary"] = {"start": "2024-01-02", "observed_dates": 4, "scheduled_dates": 5,
                         "comparison_dates": 3, "matched_prefix_sessions": 90, "pause": pair, "reset": pair}
        r["windows"]["continuous"]["costs"]["normal"]["accounts"]["largest"].update(
            session_sharpe=.12, net_without_best_issuer=-10.,
            later={"starting_equity": 10100., "positions": 1, "pending": 2, "reservations": 6,
                   "unfilled": 1, "purchases": 7, "sales": 8, "return_pct": 1.2, "net_change": 121.2})
        _, summary = _chart(report)
        for message in ("What changed after the cutoff?", "2024-01-02", "4 of 5", "3 comparable",
                        "Continuous vs paused", "Paused vs restart", "Risk switch", "1 choice", "2 reason",
                        "Carried positions 1", "Pending at cutoff 2", "Later purchases 7", "Later sales 8",
                        "Later return +1.20%", "Session Sharpe +0.12", "Net without best issuer -10.00"):
            self.assertIn(message, summary)
        pair["rules"]["switch"]["choice_changes"] = 4
        with self.assertRaises(ValueError):
            _chart(report)

    def test_paired_changes_use_daily_units_and_distinguish_short_samples(self):
        report = _case()
        window = report["cash_reservations"]["windows"]["continuous"]
        window.update(outside_calendar_dates=1, pending_dates=2)
        for cost, n in (("normal", 80), ("doubled", 79)):
            account = window["costs"][cost]["accounts"]["swing"]
            account["paired_daily_pp"] = paired_uncertainty([.05] * n, [0.] * n)
        _, text = _chart(report)
        for label in ("Outside calendar 1", "Pending 2", "Daily vs largest +0.05 pp",
                      "5 sessions +0.05 to +0.05 pp", "20 sessions +0.05 to +0.05 pp",
                      "Too few dates for intervals"):
            self.assertIn(label, text)

    def test_short_replay_marks_each_window_unavailable_and_refuses_changed_account(self):
        case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create("slot-replay")
        path = case.root / "shared.html"
        report = case.replay("--two-stage-cash", "--cash-from", case.demo["first_signal"],
                             "--release-before", "2025-12-25", "--cash-reservations", "--funded-horizons",
                             "--order-dashboard", str(path))
        page = path.read_text(encoding="utf8")
        panel = page.split('<section class="reservation-board">', 1)[1].split("</section>", 1)[0]
        self.assertIn("Two-stage", panel)
        self.assertEqual(panel.count("No comparison dates"), 3)
        self.assertNotIn("Return 0.00%", panel)
        self.assertNotIn(report["two_stage_cash"]["review_id"], panel)
        first = report["cash_reservations"]["windows"]["continuous"]
        first["costs"]["normal"]["accounts"]["swing"]["reserved"] += 1
        changed = case.root / "changed.html"
        with self.assertRaises(ValueError):
            write_order_dashboard(report, changed)
        self.assertFalse(changed.exists())

    def test_visual_pairs_normal_and_stressed_results_without_exposing_individual_orders(self):
        report = _case()
        panel, text = _chart(report)
        self.assertNotRegex(panel, r"(<article|<script|HIDDEN|https?:|<img|url\()")
        self.assertIn('aria-hidden="true"', panel)
        for phrase in ("Who gets the cash?", "10,000.00 USD", "Participation", "Continuous", "Paused", "Restart",
                       "2023-01-04", "2024-01-10", "Withheld 3", "Competing 2", "Warmup 90",
                       "Normal costs", "Doubled costs", "Benchmark +2.00%", "Direct", "Swing only",
                       "Positional only", "Largest", "Swing first", "Positional first", "Per session", "Veto",
                       "Risk switch", "Return switch", "+8.00%", "-2.00%", "Drawdown 3.00%",
                       "vs largest +4.00 pp", "Exposure 7.00%", "Turnover 41.00%", "Observed sales 1",
                       "Profit factor Unavailable", "adverse_costs", "standard stops", "accuracy"):
            self.assertIn(phrase, text)
        self.assertIn("width:50.000000%", panel)
        self.assertIn("left:37.500000%;width:12.500000%", panel)
        del report["cash_reservations"]
        self.assertNotIn("reservation-board", _page(report))

    def test_missing_inputs_leave_sales_visible_and_do_not_resemble_idle_cash(self):
        report = _case()
        restart = report["cash_reservations"]["windows"]["restart"]
        restart.update(start=None, due=None, comparison_dates=0, competing_dates=0, missing_dates=2, unscored_dates=9)
        for cost in restart["costs"].values():
            cost["benchmark_return_pct"] = None
            for account in cost["accounts"].values():
                account.update(complete=False, return_pct=None, edge_vs_largest_pp=None, excess_vs_benchmark_pp=None,
                               max_drawdown_pct=None, turnover_pct=None, mean_exposure_pct=None, unresolved=1)
        continuous = report["cash_reservations"]["windows"]["continuous"]
        continuous["costs"]["normal"]["accounts"]["veto"].update(
            considered=0, reserved=0, unfilled=0, return_pct=0., max_drawdown_pct=0.,
            chosen={"swing": 0, "positional": 0},
            sales={"completed": 0, "wins": 0, "profit_factor": None, "mean_net_pnl": None, "net_win_rate_pct": None})
        _, text = _chart(report)
        earlier, later = text.split("Restart", 1)
        self.assertIn("Idle", earlier)
        for phrase in ("No comparison dates", "Missing 2", "Unscored 9", "Benchmark Unavailable",
                       "Return Unavailable", "Unresolved 1", "Observed sales 1"):
            self.assertIn(phrase, later)
        self.assertNotIn("Return 0.00%", later)

    def test_rejected_account_or_incompatible_study_cannot_write_the_page(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "cash.html"
            report = _case()
            with _checked(Mock(side_effect=ValueError("changed reservations"))), self.assertRaises(ValueError):
                write_order_dashboard(report, path)
            self.assertFalse(path.exists())
            for field, replacement in (("currency", "EUR"), ("challenger", "two_stage"), ("verified_accuracy", True)):
                report = _case()
                report["cash_reservations"][field] = replacement
                with self.subTest(field=field), self.assertRaises(ValueError):
                    _chart(report)
