"""Offline point-in-time shortlist summaries from synthetic observations."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.pick_dashboard import write_pick_dashboard
from stock_pick_lab.picks import pick_stocks
from tests.test_dashboard import _Page
from tests.test_evidence import fixture
from tests.test_levels import market_for
from tests.test_snapshot_diagnostics import population


def _picks():
    data = population(3)
    data["listings"][0]["lot_size"] = 100
    return pick_stocks(market_for(data), limit=1, affordable_first=True)


class PickDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "picks.html"

    def render(self, report):
        before = deepcopy(report)
        write_pick_dashboard(report, self.path)
        self.assertEqual(report, before)
        html = self.path.read_text(encoding="utf-8")
        page = _Page(html)
        self.assertIn("default-src 'none'", html)
        for tag, attrs in page.tags:
            self.assertNotIn(tag, ("script", "link", "iframe", "img", "embed", "object", "form"))
            self.assertFalse(any(key.startswith("on") or key in ("src", "href") for key in attrs))
        self.assertEqual(sum(tag == "h1" for tag, _ in page.tags), 1)
        return " ".join(" ".join(page.text).split())

    def test_rank_budget_and_two_decisions_are_visible(self):
        report = _picks()
        text = self.render(report)
        for item in ("Synthetic", "Rank to slot", "Rank 2", "Slot 1", "XNAS:007.A", "XNAS:F1",
                     "Below one lot", "100,000.00", "10,000.00", "500.00", "USD", "Unchanged",
                     report["signal_date"], report["previous_date"], "120.33", "120.40", "Rise",
                     "Stop", "119.20", "Target", "122.80", "Entry", "82", "9,930.60", "169.39", "169.88",
                     "Research only", "accuracy"):
            self.assertIn(item, text)
        self.assertNotIn(report["context"]["input_id"], text)

    def test_revisited_slots_are_distinct_from_previous_signals(self):
        report = _picks()
        report["affordability"].update(slot_refs={"XNAS:F1": "HIDDEN_REFERENCE"}, slot_checks=[
            {"ticker": name, "reason": reason, "original_rank": rank, "slot": slot}
            for name, reason, rank, slot in (("XNAS:F1", "retained", 2, 1), ("XNAS:F2", "changed", 3, None),
                                            ("XNAS:007.A", "ineligible", 1, None),
                                            ("XNAS:OLD", "not_matched", None, None))])
        row, = report["matches"]
        row.update(changed_signals=["technical", "news"], lost_signals=["news"],
                   change="improved", news_updated=True)
        row["previous"]["direction"] = "mixed"
        report["quotes"] = {"details": "HIDDEN_QUOTE"}
        row["issuer"] = "HIDDEN_ISSUER"
        text = self.render(report)
        for item in ("Same-decision", "Retained", "Changed", "Ineligible", "No match", "XNAS:OLD",
                     "Technical", "News", "Improved", "Mixed"):
            self.assertIn(item, text)
        self.assertNotIn("HIDDEN_", text)

    def test_unchanged_slot_uses_a_real_same_decision_review(self):
        data = population(3)
        market = market_for(data)
        first = pick_stocks(market, limit=2, affordable_first=True)
        retained = first["affordability"]["slot_refs"]["XNAS:F1"]
        again = pick_stocks(market, limit=2, affordable_first=True, keep_slots=[retained])
        text = self.render(again)
        self.assertIn("Slot 2 · Retained", text)
        self.assertIn("Slot 1 · Fresh choice", text)
        self.assertNotIn(retained, text)

    def test_unavailable_costs_and_missing_comparison_stay_unavailable(self):
        data = fixture()
        del data["cost_bps"]
        report = pick_stocks(market_for(data), compare_sessions=400, affordable_first=True)
        text = self.render(report)
        for item in ("No trade", "Costs unknown", "No earlier decision", "Unavailable", "No feasible"):
            self.assertIn(item, text)
        self.assertNotIn("Slot 1", text)

    def test_empty_filter_and_escaped_venue(self):
        report = pick_stocks(market_for(fixture()), direction="fall", affordable_first=True)
        report["context"]["exchange"] = '<script>alert("test")</script>'
        self.assertIn("No matches", self.render(report))
        self.assertIn("&lt;script&gt;", self.path.read_text(encoding="utf-8"))

    def test_quote_scale_and_unshown_review_does_not_hide_selected_name(self):
        data = population(51)
        data.update(unit_scale=.01)
        for listing in data["listings"]:
            if listing["ticker"] != "XNAS:F9":
                listing["lot_size"] = 10000
        text = self.render(pick_stocks(market_for(data), limit=1, affordable_first=True))
        for item in ("Rank 51", "Slot 1", "XNAS:F9", "0.01 USD", "50"):
            self.assertIn(item, text)

    def test_new_html_only_and_fail_closed_on_inconsistent_selection(self):
        report = _picks()
        with self.assertRaises(ValueError):
            write_pick_dashboard(report, self.path.with_suffix(".md"))
        counts, amounts, ineligible = (deepcopy(report) for _ in range(3))
        counts["affordability"]["selected"] = 9
        amounts["matches"][0]["current"]["levels"]["stop_loss"] = float("nan")
        ineligible["matches"][0]["affordability"]["feasible"] = False
        for invalid in ({}, pick_stocks(market_for(fixture())), counts, amounts, ineligible):
            with self.assertRaises(ValueError):
                write_pick_dashboard(invalid, self.path)
            self.assertFalse(self.path.exists())
        self.path.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            write_pick_dashboard(report, self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "keep")
