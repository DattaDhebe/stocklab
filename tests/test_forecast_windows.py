"""Exact-session traces on generated, fictional calendars."""

import unittest
from datetime import UTC, timedelta
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.shortlist import audit_shortlists
from tests import test_forecasts


class ForecastWindowTests(unittest.TestCase):
    def setUp(self):
        self.c = test_forecasts.ForecastTests()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def test_decision_clock_and_reservation_are_bound_before_any_grade(self):
        c = self.c
        capture = c.reserve(253, .5)
        pending, = c.review(257)["window_audit"]["windows"]
        self.assertEqual(pending["registration"], "recorded")
        self.assertEqual(pending["reservation_id"], capture["reservation_id"])
        self.assertEqual(pending["signal_date"], c.days[253].isoformat())
        self.assertEqual(pending["entry_date"], c.days[254].isoformat())
        self.assertEqual(pending["matures_on"], c.days[258].isoformat())
        opening = c.market.evidence._source.calendar[c.days[254]].opening
        self.assertEqual(pending["entry_utc"], opening.astimezone(UTC).isoformat())
        self.assertEqual(pending["matures_at_utc"], c.view(258).evidence.cutoff.astimezone(UTC).isoformat())
        self.assertFalse(pending["mature"])
        self.assertTrue(pending["disjoint"])
        pick, = pending["selections"]
        self.assertEqual(pick["probability"], .5)
        self.assertEqual(pick["ranks"]["calls"], 1)
        self.assertIsNone(pick["outcomes"])
        c.reserve(258, .49)
        first, second = c.review(258)["window_audit"]["windows"]
        self.assertTrue(first["mature"])
        self.assertEqual(first["shortlists"], pending["shortlists"])
        self.assertFalse(second["mature"])
        self.assertEqual(second["shortlists"]["calls"], [])
        self.assertEqual(second["shortlists"]["rank"], first["shortlists"]["rank"])
        result = c.review()
        for window in result["window_audit"]["windows"]:
            choice, = window["selections"]
            for case in ("normal", "doubled"):
                grade = choice["outcomes"][case]
                self.assertEqual(grade["status"], "completed")
                self.assertEqual(grade["correct"], (choice["probability"] >= .5) == (grade["direction"] == "rise"))
                self.assertEqual(grade["net_win"], grade["net_pnl"] > 0)
                if "calls" in choice["ranks"]:
                    self.assertEqual(grade["net_pnl"], result["disjoint"]["economics"][case]["calls"]["net"])

    def test_single_use_open_dates_do_not_silently_become_misses(self):
        view, day = self.c.view(253), self.c.days[253]
        coverage = audit_shortlists(view, {day: None}, open_dates=iter([day]))["reservation_coverage"]
        self.assertEqual((coverage["open_sessions"], coverage["missed_sessions"]), (1, 0))
        for supplied in ([day, day], 1, [None], None, "invalid"):
            with self.assertRaises(ValueError):
                audit_shortlists(view, {day: None}, open_dates=supplied)

    def test_missing_open_and_abstained_are_different_from_a_negative_forecast(self):
        c = self.c
        c.reserve(253, None)
        now = c.view(258).evidence.cutoff + timedelta(seconds=10)
        with patch("stock_pick_lab.forecasts._now", return_value=now):
            first, current = c.review(258)["window_audit"]["windows"]
        self.assertEqual((first["registration"], first["watch"], first["scored"]), ("recorded", 1, 0))
        self.assertEqual(first["selections"], [])
        self.assertEqual(current["registration"], "open")
        self.assertIsNone(current["shortlists"])
        self.assertIsNone(current["scored"])
        missed = c.review()["window_audit"]["windows"][-1]
        self.assertEqual(missed["registration"], "missed")
        self.assertTrue(missed["mature"])
        self.assertEqual(missed["selections"], [])
        self.assertIsNone(missed["reservation_id"])

    def test_overlap_and_display_never_change_the_denominator_or_fingerprint(self):
        c = self.c
        c.prepare("XNAS", "America/New_York", "USD", cadence=1)
        c.reserve(254)
        full = c.review()
        audit = full["window_audit"]
        self.assertEqual([r["disjoint"] for r in audit["windows"]], [True, False])
        self.assertEqual(full["disjoint"]["coverage"]["missed_mature_sessions"], 1)
        for limit, focus, expected in [(0, None, []), (1, None, [1]), (1, c.days[253], [0])]:
            report = c.review(window_limit=limit, signal_date=focus)
            for name in ("evidence_id", "reservation_set_id", "all", "disjoint"):
                self.assertEqual(full[name], report[name])
            details = report["window_audit"]
            self.assertEqual(details["sha256"], audit["sha256"])
            self.assertEqual(details["omitted"], 2 - len(expected))
            self.assertEqual(details["windows"], [audit["windows"][i] for i in expected])

    def test_mature_book_requires_matching_grades_even_when_output_is_hidden(self):
        self.c.reserve(253)
        with patch("stock_pick_lab.shortlist._grade", return_value={}), self.assertRaises(ValueError):
            self.c.review(window_limit=0)

    def test_unknown_price_state_and_unpaired_sales_fail_closed(self):
        self.c.reserve(253)
        for name, value in (("_direction", "pending"), ("_Ledger.pair", None), ("_Directions.add", None)):
            with patch("stock_pick_lab.shortlist." + name, return_value=value), self.assertRaises(ValueError):
                self.c.review()

    def test_non_elapsed_dates_and_invalid_limits_are_rejected(self):
        c = self.c
        for value in (True, -1, 101, 1.0, None):
            with self.assertRaises(ValueError):
                c.review(window_limit=value)
        for day in (c.days[258], c.days[252], c.days[253].isoformat()):
            with self.assertRaises(ValueError):
                c.review(257, signal_date=day)

    def test_server_review_flags_must_be_explicit_and_bound_to_a_study(self):
        c = self.c
        for flags in (["--window-limit", "0"], ["--signal-date", str(c.days[253])],
                      ["--forecast-review"], ["--witness-key", "ab"], ["--receipts", str(c.book)]):
            args = parser().parse_args(["serve", "--evidence", str(c.evidence), "--as-of", str(c.days[-1]),
                                        "--selector", "full", *flags])
            with patch("stock_pick_lab.__main__.serve", side_effect=AssertionError("served")), self.assertRaises(
                ValueError
            ):
                run(args)
