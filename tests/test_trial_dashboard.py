"""Offline view of synthetic frozen probability trials."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.forecasts import _PLAN, _VERSION
from stock_pick_lab.trial_dashboard import write_trial_dashboard
from stock_pick_lab.validation import review_trial
from tests.test_dashboard import _Page
from tests.test_policy_payoffs import trial_with_ties
from tests.test_validation import example, pending


class TrialDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "trial.html"

    def render(self, report):
        write_trial_dashboard(report, self.path)
        self.html = self.path.read_text(encoding="utf-8")
        self.page = _Page(self.html)
        return " ".join(" ".join(self.page.text).split())

    def test_separates_outer_test_from_earlier_fills_and_fixed_group_from_reassessment(self):
        text = self.render(review_trial(trial_with_ties("XTKS")))
        for label in ("synthetic", "XTKS", "300 / 300", "120 / 120", "1,190 / 1,095",
                      "Hit rate", "40 of 80", "39.30% to 60.70%", "95% Wilson", "80% hypothesis",
                      "Classification accuracy", "Positive expectancy", "32 of 48", "16 of 48",
                      "16 below", "16 without", "32 fills", "16 wins lost", "+0.50%", "-0.50%",
                      "Break-even probability", "80.00%", "90.00%", "Unverified"):
            self.assertIn(label, text)
        self.assertIn('aria-hidden="true"', self.html)
        self.assertIn("<caption>", self.html)

    def test_abstentions_do_not_become_wins_or_zero_returns(self):
        trial = example("XLON")
        for row in trial["rows"]:
            if row["probability"] is not None:
                row["probability"] = 0.05
        text = self.render(review_trial(trial))
        self.assertIn("80 below", text)
        self.assertIn("No supported forecasts", text)
        self.assertIn("100.00%", text)  # Every stressed non-win correctly classified.
        self.assertIn("0 of 80", text)
        self.assertNotIn("0 of 0", text)

    def test_high_win_count_does_not_hide_a_negative_average_or_unfilled_slots(self):
        trial = trial_with_ties("XLON")
        for i, row in enumerate(trial["rows"]):
            if row["date"] >= trial["starts"]["outer_test"]:
                row.update(net=.01 if i % 4 else -.1, double_net=-.11)
        trial["rows"].append(dict(trial["rows"][-1], ticker="XLON:MISS", state="unfilled", net=None, double_net=None))
        text = self.render(review_trial(trial))
        self.assertIn("1 unfilled outer", text)
        self.assertIn("24 of 32 fills earned money", text)
        self.assertIn("mean return was -1.75%", text)

    def test_insufficient_evidence_never_charts_outcomes(self):
        trial = example("NSE")
        pending(trial["rows"][-1])
        text = self.render(review_trial(trial))
        self.assertIn("Insufficient evidence", text)
        self.assertIn("299 / 300", text)
        self.assertIn("1 unresolved", text)
        self.assertNotIn("95% Wilson", text)
        self.assertNotIn("Positive expectancy", text)
        self.assertNotIn("0.00%", text)

    def test_no_identifiers_or_active_content(self):
        report = review_trial(trial_with_ties())
        report["exchange"] = '<script src="//bad"></script>'
        report["evidence_id"] = "hidden-id"
        self.render(report)
        self.assertIn("&lt;script", self.html)
        self.assertIn("default-src 'none'", self.html)
        for word in ("hidden-id", "XNAS:001", "external-v1", "fixed-v1", "fixture-v1",
                     report["exchange"], str(self.path), "@import", "url("):
            self.assertNotIn(word, self.html)
        for tag, attributes in self.page.tags:
            self.assertNotIn(tag, {"script", "link", "img", "iframe", "embed", "object"})
            self.assertFalse({"src", "href"} & attributes.keys())
            if tag == "th":
                self.assertIn(attributes.get("scope"), ("row", "col"))

    def test_reject_inconsistent_coverage_or_nonfinite_values_before_opening_file(self):
        for field, bad in (("hit_rate_pct", float("nan")), ("wins", True), ("completed", 70)):
            report = review_trial(trial_with_ties())
            report["outer"]["net"][field] = bad
            with self.assertRaises(ValueError):
                write_trial_dashboard(report, self.path)
        report = review_trial(trial_with_ties())
        report["outer"]["net"]["policy_payoffs"]["realized"]["positive"]["double_cost"]["completed"] -= 1
        with self.assertRaises(ValueError):
            write_trial_dashboard(report, self.path)
        self.assertFalse(self.path.exists())

    def test_refuses_overwrites_non_html_paths_and_forecast_books(self):
        report = review_trial(example())
        with self.assertRaises(ValueError):
            write_trial_dashboard(report, self.path.with_suffix(".txt"))
        self.path.write_text("original", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            write_trial_dashboard(report, self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "original")
        (self.path.parent / _PLAN).write_text(json.dumps({"format": 1, "experiment": _VERSION}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "forecast book"):
            write_trial_dashboard(report, self.path.with_name("other.html"))
