"""Synthetic next-session evidence rendered independently of a stock forecast."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.pick_dashboard import write_pick_dashboard
from stock_pick_lab.picks import pick_stocks
from tests.test_dashboard import _Page
from tests.test_entry_reviews import announce, market, review, tape
from tests.test_evidence import fixture
from tests.test_levels import market_for
from tests.test_pick_dashboard import _picks


def _report():
    report = _picks()
    report["entry_checks"] = {
        "required": False, "examined": 3, "covered": 1, "excluded": 0, "trading_authority": False,
        "reasons": {"action_announced": 1, "review_missing": 1},
        "examples": [{"ticker": "XNAS:F1", "reason": "action_announced"},
                     {"ticker": "XNAS:F2", "reason": "review_missing"}],
    }
    item, = report["matches"]
    item["previous"]["entry_review"] = {
        "session": "2025-10-16", "status": "covered", "reason": "covered",
        "expires_at": "2025-10-16T18:00:00+00:00", "actions": [], "review_id": "PRIVATE_PREVIOUS",
    }
    item["current"]["entry_review"] = {
        "session": "2025-10-17", "status": "blocked", "reason": "action_announced", "expires_at": None,
        "actions": [{"kind": "split", "known_at": "2025-10-16T16:32:00+00:00", "ex_date": "2025-10-17",
                     "private": "PRIVATE_ACTION"}], "review_id": "PRIVATE_CURRENT",
    }
    return report


class EntryReviewDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "picks.html"

    def render(self, report):
        saved = deepcopy(report)
        write_pick_dashboard(report, self.path)
        self.assertEqual(report, saved)
        html = self.path.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE_", html)
        page = _Page(html)
        self.assertFalse(any(tag in ("script", "img", "iframe", "form", "link") for tag, _ in page.tags))
        return " ".join(" ".join(page.text).split())

    def test_known_action_can_block_the_entry_review_while_the_signal_still_rises(self):
        text = self.render(_report())
        for phrase in ("Next-session review", "1 of 3 covered", "Informational", "XNAS:F2", "Missing review",
                       "Previous", "Covered", "2025-10-16", "18:00 UTC", "Current", "Blocked", "Split",
                       "2025-10-17", "16:32 UTC", "Rise", "Target", "Research only"):
            self.assertIn(phrase, text)

    def test_required_review_explains_exclusions_before_the_display_limit(self):
        report = _report()
        report["entry_checks"].update(required=True, examined=5, covered=3, excluded=2)
        item, = report["matches"]
        item["current"]["entry_review"] = dict(item["previous"]["entry_review"], session="2025-10-17",
                                                expires_at="2025-10-17T17:00:00Z")
        report["entry_checks"]["examples"][0]["ticker"] = "XNAS:F3"
        text = self.render(report)
        for phrase in ("Coverage required", "3 of 5 covered", "2 excluded", "before the display limit",
                       "17:00 UTC", "Slot 1", "XNAS:F3"):
            self.assertIn(phrase, text)

    def test_quote_window_uses_effective_times_and_preserves_legacy_expiry(self):
        report = _report()
        item, = report["matches"]
        item["current"]["entry_review"] = dict(
            item["previous"]["entry_review"], session="2025-10-17", opens_at="2025-10-17T09:35:00-04:00",
            expires_at="2025-10-17T13:35:00.000001Z", coverage_expires_at="2025-10-17T18:00:00Z",
        )
        report["entry_checks"].update(covered=3, reasons={}, examples=[])
        text = self.render(report)
        self.assertIn("Opens 2025-10-17 13:35 UTC", text)
        self.assertIn("Expires 2025-10-17 13:35:00.000001 UTC (exclusive)", text)
        self.assertNotIn("Expires 2025-10-17 18:00", text)
        self.assertIn("Expires 2025-10-16 18:00 UTC (exclusive)", text)
        self.assertEqual(text.count("Opens "), 1)

    def test_no_usable_quote_explains_the_deadline_without_showing_a_window(self):
        report = _report()
        item, = report["matches"]
        item["previous"] = None
        item["current"]["entry_review"].update(
            status="unavailable", reason="no_quote_window", actions=[], opens_at=None,
            coverage_expires_at="2025-10-17T13:30:00Z",
        )
        report["entry_checks"].update(covered=0, reasons={"no_quote_window": 3},
                                      examples=[{"ticker": item["ticker"], "reason": "no_quote_window"}])
        text = self.render(report)
        self.assertIn("No time for a quote before the deadline", text)
        self.assertIn("Evidence deadline 2025-10-17 13:30 UTC", text)
        self.assertIn("Unavailable", text)
        self.assertNotIn("Opens ", text)
        self.assertNotIn("Expires ", text)

    def test_invalid_quote_windows_cannot_render_as_covered(self):
        for changes in ({"opens_at": None}, {"opens_at": "2025-10-16T18:00:00Z"},
                        {"opens_at": "2025-10-16T19:00:00Z"}, {"opens_at": "2025-10-16"},
                        {"opens_at": "2025-10-16T13:35:00Z", "coverage_expires_at": "2025-10-16T17:59:00Z"}):
            report = _report()
            report["matches"][0]["previous"]["entry_review"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                write_pick_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_missing_session_and_csv_have_no_inferred_coverage(self):
        report = _report()
        current = report["matches"][0]["current"]["entry_review"]
        current.update(session=None, status="unavailable", reason="session_missing", actions=[])
        report["matches"][0]["previous"]["entry_review"] = None
        report["entry_checks"].update(covered=0, reasons={"session_missing": 3}, examples=[])
        text = self.render(report)
        self.assertIn("0 of 3 covered", text)
        self.assertIn("Next session unknown", text)
        self.assertIn("Review unavailable", text)
        self.assertNotIn("Expires", text)

    def test_no_matches_cannot_imply_complete_coverage(self):
        report = pick_stocks(market_for(fixture()), direction="fall", affordable_first=True)
        report["entry_checks"] = {"required": False, "examined": 0, "covered": 0, "trading_authority": False,
                                  "reasons": {}, "examples": [], "excluded": 0}
        text = self.render(report)
        self.assertIn("No stocks examined", text)
        self.assertNotIn("0 of 0 covered", text)

    def test_plain_csv_needs_dated_evidence_and_examples_are_inert(self):
        report = _report()
        for key in ("previous", "current"):
            report["matches"][0][key]["entry_review"] = None
        reason = "dated_evidence_required"
        report["entry_checks"].update(covered=0, reasons={reason: 3},
                                      examples=[{"ticker": "<script>example</script>", "reason": reason}])
        text = self.render(report)
        self.assertEqual(text.count("Review unavailable"), 2)
        self.assertIn("Dated evidence required", text)
        self.assertIn("&lt;script&gt;", self.path.read_text(encoding="utf-8"))

    def test_exchange_dates_and_precise_utc_times_stay_distinct(self):
        report = _report()
        action, = report["matches"][0]["current"]["entry_review"]["actions"]
        action["known_at"] = "2025-10-16T00:12:01.000000001+09:00"
        text = self.render(report)
        self.assertIn("Ex-date 2025-10-17", text)
        self.assertIn("Known 2025-10-15 15:12:01.000000001 UTC", text)

    def test_reviewed_uk_session_and_announced_dividend_render_from_the_pick_report(self):
        data = tape("XLON", "Europe/London", "GBP", .01, 1)
        review(data, index=-3)
        announce(data, kind="dividend", amount=1.25)
        report = pick_stocks(market(data), affordable_first=True)
        text = self.render(report)
        for phrase in ("Covered", "Dividend", "Blocked", "Ex-date 2025-10-20", "GBP", "0 of 1 covered"):
            self.assertIn(phrase, text)

    def test_empty_required_result_keeps_the_reason_and_example(self):
        data = tape()
        report = pick_stocks(market(data), affordable_first=True, require_entry_review=True)
        text = self.render(report)
        for phrase in ("1 excluded", "Missing review", "No matches", data["listings"][0]["ticker"]):
            self.assertIn(phrase, text)

    def test_legacy_dashboard_omits_the_new_section(self):
        report = _report()
        del report["entry_checks"]
        for key in ("previous", "current"):
            del report["matches"][0][key]["entry_review"]
        text = self.render(report)
        self.assertNotIn("Next-session review", text)
        self.assertIn("Rank to slot", text)

    def test_inconsistent_coverage_cannot_render_a_confident_result(self):
        for changes in ({"covered": True}, {"covered": 2}, {"excluded": 1}, {"trading_authority": True},
                        {"covered": 2, "examined": 4}, {"required": True, "excluded": 2, "examined": 5, "covered": 3}):
            report = _report()
            report["entry_checks"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                write_pick_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_inconsistent_or_ambiguous_dates_do_not_produce_a_page(self):
        for changes in ({"expires_at": "2025-10-16T18:00:00Z"}, {"status": "covered"}, {"actions": []},
                        {"session": "2025-10-18"},
                        {"actions": [{"kind": "split", "ex_date": "2025-10-17", "known_at": "2025-10-16"}]}):
            report = _report()
            report["matches"][0]["current"]["entry_review"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                write_pick_dashboard(report, self.path)
            self.assertFalse(self.path.exists())
