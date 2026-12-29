"""Exact-session traces on generated, fictional calendars."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, timedelta
from importlib.util import find_spec
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.server import serve
from stock_pick_lab.shortlist import audit_shortlists
from tests import test_forecasts


class ForecastWindowTests(unittest.TestCase):
    def setUp(self):
        self.c = test_forecasts.ForecastTests()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def test_pending_and_mature_counts_are_checked_even_for_a_hidden_schedule(self):
        c = self.c
        c.reserve(253)
        c.reserve(258)
        from stock_pick_lab import shortlist

        original = shortlist._Schedule.report

        def inflate(schedule, *args):
            summary = original(schedule, *args)
            summary["coverage"]["mature_sessions"] += 1
            summary["coverage"]["pending_sessions"] -= 1
            return summary

        with patch.object(shortlist._Schedule, "report", inflate), self.assertRaises(ValueError):
            c.review(258, window_limit=0)

    @unittest.skipUnless(find_spec("mcp"), "Install mcp to test server startup")
    def test_server_keeps_receipt_clock_separate_from_the_outcome_cutoff(self):
        c = self.c
        c.reserve(253)
        c.reserve(258)
        market = c.view(258)
        history = load_forecast_history(market, c.book, c.study_id)
        review = c.review(258)
        first, current = review["window_audit"]["windows"]
        self.assertGreater(current["recorded_utc"], first["matures_at_utc"])
        limited = c.review(258, signal_date=c.days[253])
        self.assertEqual(limited["window_audit"]["omitted"], 1)
        with patch("mcp.server.fastmcp.FastMCP.run") as start:
            serve(market, history=history, forecast_review=limited)
            start.assert_called_once()
            start.reset_mock()
            partial = deepcopy(limited)
            partial["window_audit"]["windows"][0]["selections"] = []
            with self.assertRaises(ValueError):
                serve(market, history=history, forecast_review=partial)
            for field in ("decision_utc", "recorded_utc", "complete_before_utc", "entry_utc", "matures_at_utc"):
                changed = deepcopy(limited)
                changed["window_audit"]["windows"][0][field] = current[field]
                with self.subTest(field=field), self.assertRaises(ValueError):
                    serve(market, history=history, forecast_review=changed)
            for key in ("outcomes", "due_date_outcomes"):
                for extra in (".000000001", ".000001"):
                    changed = deepcopy(limited)
                    sale = changed["window_audit"]["windows"][0]["selections"][0][key]["normal"]
                    sale["label_available_at"] = first["matures_at_utc"].replace("+00:00", extra + "+00:00")
                    with self.subTest(key=key, extra=extra), self.assertRaises(ValueError):
                        serve(market, history=history, forecast_review=changed)
            early = deepcopy(review)
            early["window_audit"]["windows"][1]["selections"][0]["outcomes"] = first["selections"][0]["outcomes"]
            with self.assertRaises(ValueError):
                serve(market, history=history, forecast_review=early)
            start.assert_not_called()

    @unittest.skipUnless(find_spec("mcp"), "Install mcp to test server startup")
    def test_server_binds_hidden_counts_to_the_elapsed_book(self):
        c = self.c
        c.prepare("XTKS", "Asia/Tokyo", "JPY", cadence=1)
        c.reserve(253)
        c.reserve(254)
        market = c.view(258)
        history = load_forecast_history(market, c.book, c.study_id)
        review = c.review(258, window_limit=0)
        self.assertEqual((review["mature_dates"], review["pending_dates"]), (1, 1))
        with patch("mcp.server.fastmcp.FastMCP.run") as start:
            serve(market, history=history, forecast_review=review)
            start.assert_called_once()
            start.reset_mock()
            for keys in [("mature_dates",), ("pending_dates",), ("recorded_dates",), ("window_audit", "total"),
                         ("all", "coverage", "pending_sessions"), ("disjoint", "coverage", "mature_sessions"),
                         ("all", "direction", "normal", "scored", "scored"),
                         ("due_date_comparison", "all", "offers", "calls", "mature"),
                         ("all", "execution_counts", "normal", "calls", "completed")]:
                changed = deepcopy(review)
                row = changed
                for k in keys[:-1]:
                    row = row[k]
                row[keys[-1]] += 1
                with self.subTest(keys=keys), self.assertRaises(ValueError):
                    serve(market, history=history, forecast_review=changed)
            start.assert_not_called()

    def test_late_correction_preserves_fifth_decision_scores_and_fills(self):
        c = self.c
        for venue in [("XNAS", "America/New_York", "USD"), ("NSE", "Asia/Kolkata", "INR"),
                      ("XLON", "Europe/London", "GBP"), ("XTKS", "Asia/Tokyo", "JPY")]:
            with self.subTest(exchange=venue[0]):
                c.prepare(*venue)
                c.reserve(253, .75)
                c.reserve(258, None)
                original = c.review()
                c.data["bars"].append(dict(c.data["bars"][2 * 258], close=120, low=119, revision=1,
                                           received_at=c.data["sessions"][259]["open"]))
                c.evidence.write_text(json.dumps(c.data), encoding="utf8")
                c.market = load_evidence(c.evidence, c.days[-1]).market(selector="full")
                amended = c.review()
                self.assertEqual(original["reservation_set_id"], amended["reservation_set_id"])
                self.assertNotEqual(original["evidence_id"], amended["evidence_id"])
                self.assertEqual(amended["due_date_comparison"], original["due_date_comparison"])
                first = amended["window_audit"]["windows"][0]
                pick, = first["selections"]
                for cost in ("normal", "doubled"):
                    due, current = pick["due_date_outcomes"][cost], pick["outcomes"][cost]
                    self.assertEqual((due["direction"], current["direction"]), ("rise", "fall"))
                    self.assertEqual(due["label_available_at"], first["matures_at_utc"])
                    self.assertGreater(current["label_available_at"], first["matures_at_utc"])
                    for group in ("all", "disjoint"):
                        scheduled = amended["due_date_comparison"][group]
                        self.assertEqual(scheduled, original[group])
                        self.assertEqual(scheduled["direction"][cost]["calls"]["brier"], .0625)
                        self.assertEqual(amended[group]["direction"][cost]["calls"]["brier"], .5625)
                        self.assertEqual(scheduled["economics"][cost]["calls"]["net"], due["net_pnl"])
                        changes = amended["outcome_revisions"][group][cost]
                        self.assertEqual(changes["compared"], 1)
                        self.assertEqual(changes["direction_changed"], 1)
                        self.assertEqual(changes["net_win_flipped"], int(due["net_win"] != current["net_win"]))
                hidden = c.review(window_limit=0)
                for field in ("evidence_id", "outcome_revisions", "due_date_comparison"):
                    self.assertEqual(amended[field], hidden[field])
                self.assertFalse(amended["verified_accuracy"])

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
        self.assertIsNone(pick["due_date_outcomes"])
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

    def test_later_withdrawal_on_overlapping_window_keeps_original_sale(self):
        c = self.c
        c.prepare("XLON", "Europe/London", "GBP", cadence=1)
        c.reserve(253)
        c.reserve(254)
        original = c.review()
        c.data["bars"].append(dict(c.data["bars"][2 * 259], revision=1, withdrawn=True,
                                   received_at=c.data["sessions"][260]["open"]))
        c.evidence.write_text(json.dumps(c.data), encoding="utf8")
        c.market = load_evidence(c.evidence, c.days[-1]).market(selector="full")
        revised = c.review(signal_date=c.days[253])
        self.assertEqual(revised["outcome_revisions"]["all"]["normal"]["no_longer_completed"], 1)
        self.assertEqual(revised["outcome_revisions"]["disjoint"]["normal"]["no_longer_completed"], 0)
        self.assertEqual(revised["due_date_comparison"]["all"], original["all"])
        self.assertIsNone(revised["all"]["economics"])
        self.assertIn("revised_selection_outcomes", revised["limitations"])
        self.assertNotIn("revised_selection_outcomes", original["limitations"])

    def test_late_receipts_keep_every_due_date_gap_even_with_no_display_rows(self):
        c = self.c
        c.reserve(253)
        for i in (255, 257):
            c.data["bars"][2*i]["received_at"] = c.data["sessions"][259]["open"]
        c.evidence.write_text(json.dumps(c.data), encoding="utf8")
        c.market = load_evidence(c.evidence, c.days[-1]).market(selector="full")
        result = c.review()["window_audit"]
        selection, = result["windows"][0]["selections"]
        self.assertEqual(selection["session_gaps"], [])
        self.assertEqual(selection["due_date_session_gaps"], [
            {"date": str(c.days[i]), "reasons": ["missing_session"]} for i in (255, 257)])
        summary = result["coverage"]
        self.assertEqual(summary["selection_sessions"], 5)
        self.assertEqual(summary["due_date_gap_sessions"], 2)
        self.assertEqual(summary["gap_sessions"], 0)
        self.assertEqual(c.review(window_limit=0)["window_audit"]["coverage"], summary)
        pending = c.review(257)["window_audit"]
        self.assertEqual(pending["coverage"]["selection_sessions"], 0)
        selection, = pending["windows"][0]["selections"]
        for field in ("session_gaps", "due_date_session_gaps"):
            self.assertIsNone(selection[field])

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
