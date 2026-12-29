"""Fictional incomplete price paths and incompatible sale receipts."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from stock_pick_lab import paper_sales, shortlist
from stock_pick_lab.history import load_forecast_history
from tests import test_direction, test_forecasts, test_price_outcomes, test_sale_chain
from tests.test_evidence import fixture


class OutcomeConflictTests(unittest.TestCase):
    def example(self, example_class):
        case = example_class()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_incomplete_paths_stay_unknown_even_after_an_opening_refusal(self):
        case = self.example(test_direction.DirectionTests)
        trial = test_direction.example("XLON")
        trial["rows"] = trial["rows"][:2]
        correct, refused = trial["rows"]
        correct["closes"][-1] = 10100
        for opening, accepted in ((10000, False), (9900, True), (10200, True)):
            refused.update(open=opening, open_ok=accepted)
            for gap in (1, 4):
                with self.subTest(opening=opening, gap=gap):
                    refused["closes"][gap] = None
                    report = case.review(trial, recent=True)
                    refused["closes"][gap] = 10000
                    for cost in ("base", "stress"):
                        result = report["overall"][cost]
                        self.assertEqual((result["known"], result["unknown"], result["unfilled"]), (1, 1, 0))
                        self.assertEqual(result["model"]["accuracy_bounds"], [.5, 1])
                        adjusted = report["recent_errors"]["primary"][cost]["adjusted_model"]
                        self.assertEqual(adjusted["accuracy_bounds"], [.5, 1])
            complete = case.review(trial)["overall"]["base"]
            self.assertEqual((complete["unknown"], complete["unfilled"]), (0, 1))

    def test_visible_execution_cannot_disappear_into_an_open_lot(self):
        case = self.example(test_sale_chain.SaleChainTests)
        case.lot["exit"] = None
        case.fill["received_at"] = case.days[6]["close"]
        self.assertEqual(case.audit(5)["states"], {"open": 1})
        report = case.audit(6, limit=0)
        self.assertEqual(report["states"], {"unavailable": 1})
        self.assertEqual(report["reasons"], {"execution_without_exit": 1})
        self.assertEqual([report[k]["completed"] for k in ("price", "economic")], [0, 0])
        chain = report["chain"]
        self.assertEqual(chain["unmatched_executions"], 1)
        self.assertEqual(chain["conflicted_open_lots"], 1)
        self.assertEqual([chain[k] for k in ("checked_sales", "matched_sales", "disputed_sales")], [0, 0, 0])

    def test_delayed_lot_close_never_resolves_a_dispute_retroactively(self):
        case = self.example(test_sale_chain.SaleChainTests)
        case.exit["received_at"] = case.days[6]["close"]
        before = case.audit(5)
        self.assertEqual(before["states"], {"unavailable": 1})
        self.assertEqual(case.audit(6)["states"], {"completed": 1})
        case.exit["price"] = "80"
        self.assertEqual(case.audit(5), before)
        case.lot["exit"] = None
        self.assertEqual(case.audit(5), before)

    def test_visible_execution_conflicts_follow_each_stable_link(self):
        case = self.example(test_sale_chain.SaleChainTests)
        case.lot["exit"] = None
        unrelated = dict(case.fill, lot_id="other", position_id="other_hold", entry_id="other_buy",
                         opened_at=case.days[2]["open"])
        case.book["executions"] = [unrelated]
        self.assertEqual(case.audit()["states"], {"open": 1})
        for key in ("lot_id", "position_id", "entry_id", "opened_at"):
            with self.subTest(link=key):
                case.book["executions"] = [unrelated, dict(unrelated, **{key: case.fill[key]})]
                case.unavailable("execution_without_exit")

    def test_executed_holding_retains_each_purchase_link_after_lot_ids_change(self):
        case = self.example(test_sale_chain.SaleChainTests)
        case.lot["exit"] = None
        shifted = {key: test_sale_chain.stamp(case.hold[key], microseconds=1) for key in ("entry_at", "opened_at")}
        unrelated = dict(case.hold, lot_id="restored", entry_id="another", **shifted)
        case.fill.update(lot_id="restored", entry_id="another", opened_at=shifted["opened_at"])
        case.book["positions"] = [unrelated]
        self.assertEqual(case.audit()["states"], {"open": 1})
        for field in ("entry_id", "entry_at", "opened_at"):
            with self.subTest(link=field):
                value = case.hold[field]
                if field != "entry_id":
                    offset = timezone(timedelta(hours=5, minutes=45))
                    value = datetime.fromisoformat(value).astimezone(offset).isoformat()
                    other = dict(unrelated, ticker="XNAS:OTHER", **{field: value})
                    case.book["positions"] = [other]
                    self.assertEqual(case.audit()["states"], {"open": 1})
                case.book["positions"] = [dict(unrelated, **{field: value})]
                case.unavailable("execution_without_exit")

    def test_only_visible_executed_positions_dispute_a_restored_lot(self):
        case = self.example(test_sale_chain.SaleChainTests)
        case.lot["exit"] = None
        case.hold.update(lot_id="other", received_at=case.days[5]["close"])
        case.fill.update(lot_id="other", entry_id="other_buy", opened_at=case.days[2]["open"])
        # This duplicate has no execution. Its order must never decide the outcome.
        case.book["positions"].append(dict(case.hold, id="unclaimed", received_at=case.days[3]["close"]))
        self.assertEqual(case.audit(4)["states"], {"open": 1})
        case.fill["received_at"] = case.days[6]["close"]
        self.assertEqual(case.audit(5)["states"], {"open": 1})
        report = case.audit(6)
        self.assertEqual(report["reasons"], {"execution_without_exit": 1})
        self.assertEqual(report["chain"]["conflicted_open_lots"], 1)
        self.assertEqual(report["chain"]["checked_sales"], 0)
        self.assertEqual([report[k]["completed"] for k in ("price", "economic")], [0, 0])
        case.book["positions"].reverse()
        self.assertEqual(case.audit(6), report)
        summary = case.audit(6, limit=0)
        self.assertEqual(summary["details"], [])
        for key in ("review_id", "chain", "states", "reasons"):
            self.assertEqual(summary[key], report[key])

    def test_sales_summary_rejects_a_grade_on_an_unsettled_row(self):
        case = self.example(test_sale_chain.SaleChainTests)
        inspect = paper_sales._inspect
        for state in ("pending_income", "open", "unavailable", "rejected"):
            with (
                self.subTest(state=state),
                patch.object(paper_sales, "_inspect",
                             side_effect=lambda *a, status=state: dict(inspect(*a), status=status)),
                self.assertRaises(ValueError),
            ):
                case.audit(limit=0)

    def test_forward_windows_verify_even_the_omitted_grades(self):
        case = self.example(test_forecasts.ForecastTests)
        case.reserve(253)
        grade = shortlist._grade

        def altered(*args):
            grades = grade(*args)
            pair = next(iter(grades.values()))
            direction, fill = pair["normal"]
            if conflict == "terms":
                pair["normal"] = pair["doubled"]
            elif conflict == "direction":
                pair["normal"] = ("fall" if direction == "rise" else "rise", fill)
            else:
                pair["normal"] = (direction, replace(fill, status="pending"))
            return grades

        for conflict in ("terms", "direction", "status"):
            with (
                self.subTest(conflict=conflict),
                patch.object(shortlist, "_grade", side_effect=altered),
                self.assertRaises(ValueError),
            ):
                case.review(window_limit=0)

    def test_completed_sales_cannot_carry_an_opening_refusal(self):
        with patch.object(shortlist, "_direction", return_value="unfilled"), self.assertRaises(ValueError):
            test_price_outcomes.audit(fixture(count=210), {199: .7})
        case = self.example(test_forecasts.ForecastTests)
        case.reserve(253)
        view = case.view(258)
        history = load_forecast_history(view, case.book, case.study_id)
        with patch("stock_pick_lab.history._direction", return_value="unfilled"), self.assertRaises(ValueError):
            history.last_mature(view, "XNAS:007.A")
