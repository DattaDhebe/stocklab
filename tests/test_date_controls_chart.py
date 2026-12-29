"""Fictional funded comparisons of omitted days and changes on retained days."""

import unittest

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.order_dashboard import _page
from tests.test_dashboard import _Page
from tests.test_date_controls import competing
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_order_dashboard import _report


def _review(mode="mixed"):
    if mode in ("pending", "halted", "three"):
        data = fixture(count=272)
        if mode == "halted":
            data["bars"][2 * 255]["received_at"] = data["sessions"][256]["open"]
        view = market(data, 254 if mode == "pending" else -1)
        batches = {252: [offer(view, 252, score="below_prior")], 253: [offer(view, 253)]}
        if mode == "three":
            batches[254] = [offer(view, 254, score="below_prior")]
    else:
        view, batches = competing()
        if mode == "all":
            batches[252][0]["score"] = "kept"
    for rows in batches.values():
        for row in rows:
            row["refit"] = row["score"]
    terms = {k: _terms(view, None, 100000, i) for i, k in enumerate(("normal", "doubled"), 1)}
    funded = compare_accounts(view, tuple(batches), {"swing": batches}, {"swing": 15}, terms,
                              100000, FundingOptions(date_controls=True), 0, set(),
                              recover_sales=True, order_review=True)
    return {"context": view.context(), "funded": funded}


def _section(page):
    return page.split('<section class="date-controls">', 1)[1].split("</section>", 1)[0]


def _text(html):
    return " ".join(" ".join(_Page(html).text).split())


class DateControlsChartTests(unittest.TestCase):
    def test_legacy_and_injected_reports(self):
        report = _report()
        self.assertNotIn("Dates and stock choices", _page(report))
        report["funded"]["scenarios"][0]["date_controls"] = {}
        with self.assertRaises(ValueError):
            _page(report)

    def test_date_savings_can_coincide_with_a_larger_loss_on_retained_dates(self):
        page = _page(_review())
        articles = page.split("<article")[1:]
        self.assertEqual(len(articles), 6)
        for article in articles:
            heading = article.split("<h2>")[1].split("</h2>")[0]
            self.assertEqual("Dates and stock choices" in article, heading.startswith(("Original", "Confirmed")))
        panel = _section(articles[0])
        text = _text(panel)
        for label in ("Eligible dates 2", "Kept dates 1", "Skipped dates 1", "Mixed dates 1",
                      "Two or more confirmations 0", "Net change · USD -238.22", "Skipping dates +19.76",
                      "Filtering stocks on kept dates -257.98", "Matched dates", "+83.70",
                      "Shifted schedules", "Better 0", "Tied 0", "Worse 1", "Net +63.94",
                      "Sales 1 · Drawdown 0.03%", "quarter", "overlap"):
            self.assertIn(label, text)
        self.assertEqual(panel.count('class="mark-axis"'), 2)
        self.assertIn("left:0.00000%;width:50.00000%", panel)
        self.assertIn("left:50.00000%;width:3.", panel)
        self.assertNotIn("XNAS:ALT", panel)
        self.assertIn("Net +37.03", _text(_section(articles[3])))

    def test_distinct_alternatives_show_the_range_and_median(self):
        panel = _text(_section(_page(_review("three"))))
        self.assertIn("2 alternatives", panel)
        self.assertRegex(panel, r"Low [+][0-9.]+ · Median [+][0-9.]+ · High [+][0-9.]+")

    def test_no_distinct_rotation_and_safe_currency(self):
        report = _review("all")
        report["funded"]["currency"] = "USD<img>"
        panel = _section(_page(report))
        self.assertIn("No distinct schedule", panel)
        self.assertIn("USD&lt;img&gt;", panel)
        self.assertNotIn("<img>", panel)
        self.assertNotIn("Median", panel)

    def test_incomplete_accounts_withhold_cash_changes(self):
        for mode in ("pending", "halted"):
            with self.subTest(mode=mode):
                panel = _section(_page(_review(mode)))
                self.assertIn("Comparison incomplete", panel)
                self.assertIn("Eligible dates", panel)
                expected = "Settled schedules · 0 of 1" if mode == "halted" else "Shifted results unavailable"
                self.assertIn(expected, panel)
                for label in ("Net change", "mark-axis", "Median", "Better", "Worse"):
                    self.assertNotIn(label, panel)

    def test_missing_or_changed_comparisons_are_rejected(self):
        report = _review()
        key = report["funded"]["date_controls_id"]
        report["funded"]["date_controls_id"] = "x"
        with self.assertRaises(ValueError):
            _page(report)
        report["funded"]["date_controls_id"] = key
        case = report["funded"]["scenarios"][0]
        data = case.pop("date_controls")
        with self.assertRaises(ValueError):
            _page(report)
        case["date_controls"] = data
        data["effects"]["total"] = "99"
        with self.assertRaises(ValueError):
            _page(report)
