"""Independent date gates on fictional offers, including a later competing purchase."""

import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.horizon_funding import FundingOptions
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


def competing():
    data = fixture(count=272)
    data["bars"][506]["open"] += .25
    one = market(data)
    rows = [offer(one, i, score="below_prior") for i in (252, 253)]
    original = rows[0]["ticker"]
    listing = next(x for x in data["listings"] if x["ticker"] == original)
    extra = {"ticker": "XNAS:ALT", "issuer": "TOWN", "sector": "banks"}
    data["listings"].append({**listing, **extra})
    for row in list(data["bars"]):
        if row["ticker"] == original:
            other = dict(row, ticker=extra["ticker"], issuer=extra["issuer"])
            if row["date"] == data["sessions"][255]["date"]:
                other["low"] = 90
            data["bars"].append(other)
    return market(data), {252: rows[:1], 253: [rows[1], dict(rows[1], rank=2, score="kept", **extra)]}


class DateControlTests(unittest.TestCase):
    def test_day_gate_and_stock_filter_can_change_cash_in_opposite_directions(self):
        view, batch = competing()
        previous = compare(view, batch)
        result = compare(view, batch, date_controls=True)
        self.assertNotEqual(previous["comparison_id"], result["comparison_id"])
        self.assertEqual(result["comparison_id"], compare(view, batch, date_controls=True, detail=0)["comparison_id"])
        for old, case in zip(previous["scenarios"], result["scenarios"], strict=True):
            self.assertEqual({k: case[k] for k in old}, old)
            item = case["date_controls"]
            self.assertTrue(item["complete"])
            self.assertEqual([item[k] for k in ("planned_dates", "observed_dates", "eligible_dates",
                                                "kept_dates", "skipped_dates", "mixed_dates", "multiple_dates")],
                             [2, 2, 2, 1, 1, 1, 0])
            self.assertEqual(item["multiple"]["completed"], 0)
            self.assertIsNone(item["multiple"]["net_win_rate_pct"])
            effects = item["effects"]
            self.assertGreater(Decimal(effects["dates"]), 0)
            self.assertLess(Decimal(effects["within_dates"]), 0)
            self.assertEqual(Fraction(effects["total"]),
                             Fraction(effects["dates"]) + Fraction(effects["within_dates"]))
            self.assertEqual(Fraction(item["matched"]["net"]) - Fraction(item["original"]["net"]),
                             Fraction(effects["dates"]))
            rotations = item["rotations"]
            self.assertEqual(rotations["status"], "complete")
            self.assertEqual(rotations["alternatives"], 1)
            self.assertEqual(rotations["low_net"], rotations["high_net"])
            self.assertEqual(rotations["worse"], 1)

    def test_unfilled_offer_still_counts_as_a_confirmation(self):
        view = market(fixture(count=268))
        row = dict(offer(view, 252), expected_gross=0)
        item = compare(view, {252: [row]}, date_controls=True)["scenarios"][0]["date_controls"]
        self.assertEqual(item["kept_dates"], 1)
        self.assertEqual(item["matched"]["reserved"], 0)
        self.assertIsNone(item["matched"]["wilson_95_pct"])
        self.assertEqual(item["rotations"]["status"], "no_alternatives")
        self.assertIsNone(item["rotations"]["better"])

    def test_gap_suppresses_comparisons_and_never_becomes_a_skipped_day(self):
        view = market(fixture(count=270))
        result = compare(view, {252: [offer(view, 252)]}, schedules=(252, 253), date_controls=True)
        item = result["scenarios"][0]["date_controls"]
        self.assertFalse(item["complete"])
        self.assertEqual(item["matched"]["halt_reason"], "missing_reservation")
        self.assertEqual(item["observed_dates"], 1)
        self.assertEqual(item["skipped_dates"], 0)
        self.assertIsNone(item["effects"])
        self.assertEqual(item["rotations"]["status"], "unavailable")

    def test_both_votes_enable_the_stricter_account_without_reordering(self):
        view, rows = competing()
        rows[253][0]["score"] = "kept"
        item = compare(view, rows, date_controls=True)["scenarios"][0]["date_controls"]
        self.assertEqual(item["multiple_dates"], 1)
        self.assertEqual(item["matched"], item["multiple"])
        self.assertEqual(item["effects"]["within_dates"], "0")

    def test_split_grid_and_stop_policy_keep_every_date_control_separate(self):
        view, rows = competing()
        result = compare(view, rows, date_controls=True, stop_fill_review=True, grid=True,
                         split_on=view.sessions[253])
        self.assertEqual(len(result["scenarios"]), 24)
        for case in result["scenarios"]:
            item = case["date_controls"]
            self.assertEqual(item["planned_dates"], 1)
            self.assertEqual(item["kept_dates"], int(case["cohort"] == "later"))
            self.assertEqual(item["rotations"]["status"], "no_alternatives")
            self.assertEqual(case["stop"] == "standard", "stop_fill_review" in case)

    def test_prevent_cross_case_changes_to_reported_counts_or_cash(self):
        from stock_pick_lab.date_controls import checked_controls, controls_id

        view, rows = competing()
        result = compare(view, rows, date_controls=True)
        cases = result["scenarios"]
        self.assertEqual(controls_id(cases), result["date_controls_id"])
        self.assertNotEqual(controls_id(cases[:1]), result["date_controls_id"])
        for key in ("rotations", "effects", "matched"):
            bad = deepcopy(cases[0])
            bad["date_controls"][key] = {}
            with self.assertRaises(ValueError):
                checked_controls(bad)
        bad = dict(cases[0], date_controls=cases[1]["date_controls"])
        with self.assertRaises(ValueError):
            checked_controls(bad)
        with self.assertRaises(ValueError):
            FundingOptions(date_controls=1)

    def test_rotation_preserves_each_calendar_quarter_and_removes_repeated_schedules(self):
        from stock_pick_lab.date_controls import rotations

        first = [date(2024, 12, i) for i in range(1, 5)]
        second = [date(2025, 1, i) for i in range(1, 3)]
        last = date(2025, 4, 2)
        keep = frozenset([first[0], first[2], second[0], last])
        values = rotations(first + second + [last], keep)
        self.assertEqual(len(values), 3)
        self.assertNotIn(keep, values)
        self.assertEqual(len(set(values)), len(values))
        for active in values:
            self.assertEqual(len(active.intersection(first)), 2)
            self.assertEqual(len(active.intersection(second)), 1)
            self.assertIn(last, active)
        self.assertEqual(len(rotations(first, frozenset(first[::2]))), 1)

    def test_highest_projected_gain_control_preserves_counts_and_prefers_earlier_ties(self):
        from stock_pick_lab.date_controls import strongest

        days = [date(2025, month, day) for month in (1, 4) for day in (4, 5, 6)]
        scores = dict(zip(days, [4, 5, 5, 7, 8, 9], strict=True))
        self.assertEqual(strongest(scores, {days[0], days[3], days[4]}), {days[1], days[4], days[5]})
        view, batch = competing()
        for row in batch[253]:
            row["expected_gross"] = .05
        normal, doubled = compare(view, batch, date_controls=True)["scenarios"]
        for case in (normal, doubled):
            item = case["date_controls"]
            self.assertEqual(item["strongest"]["net"], item["rotations"]["low_net"])
            self.assertEqual(item["strongest_dates_id"], normal["date_controls"]["strongest_dates_id"])
            self.assertEqual(item["strongest"]["completed"], 1)

    def test_fictional_example_exercises_both_filters_without_training_a_model(self):
        from stock_pick_lab.__main__ import parser, run

        with TemporaryDirectory() as tmp:
            args = parser().parse_args(["demo", "--format", "date-controls", "--market", "us",
                                        "--output", str(Path(tmp) / "fixture")])
            report = run(args)
            self.assertTrue(report["synthetic"])
            self.assertFalse(report["verified_accuracy"])
            self.assertFalse(report["model_trained"])
            self.assertEqual(report["currency"], "USD")
            self.assertEqual(len(report["cases"]), 4)
            for case in report["cases"]:
                item = case["date_controls"]
                self.assertEqual((item["eligible_dates"], item["kept_dates"], item["mixed_dates"]), (8, 6, 4))
                self.assertTrue(item["complete"])
                self.assertEqual(item["rotations"]["status"], "complete")
                self.assertEqual(item["multiple_dates"], 2)
            html = Path(report["dashboard"]).read_text(encoding="utf8")
            self.assertIn("Dates and stock choices", html)
            self.assertIn("Scripted confirmations", html)
            self.assertIn("Strongest forecast", html)
            with self.assertRaises(FileExistsError):
                run(args)
