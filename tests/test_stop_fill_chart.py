"""Offline comparisons of standard stop fills with the intraday low."""

import unittest

from stock_pick_lab.horizon_funding import FundingOptions
from stock_pick_lab.order_dashboard import _page, _stop_fill_panel
from tests.test_dashboard import _Page
from tests.test_evidence import fixture
from tests.test_funded_cutoff import run_books
from tests.test_horizon_funding import market
from tests.test_order_dashboard import _report


def _review(mode="intraday", grid=False):
    data = fixture(count=271)
    bar = data["bars"][2 * 254]
    bar["low"] = 90
    if mode == "gap":
        bar["open"] = 121
    if mode == "halted":
        bar["received_at"] = data["sessions"][255]["open"]
    view = market(data, 254 if mode == "pending" else -1)
    options = FundingOptions(stop_fill_review=True, grid=grid)
    dates = (252, 255) if mode == "resized" else (252,)
    return {"context": view.context(), "funded": run_books(view, dates, options=options, order_review=True)}


def _section(html):
    return html.split('<section class="stop-fill">', 1)[1].split("</section>", 1)[0]


class StopFillChartTests(unittest.TestCase):
    def test_invalid_review_rejected_and_legacy_scenario_keeps_its_label(self):
        report = _report(detail=0)
        original = _page(report)
        self.assertIn("Standard stop", original)
        self.assertNotIn("Intraday stop fills", original)
        case = report["funded"]["scenarios"][0]
        case["stop_fill_review"] = {"standard_stop": "adverse", "stress_stop": "intraday"}
        with self.assertRaises(ValueError):
            _page(report)

    def test_only_the_selected_standard_accounts_compare_stop_fills(self):
        page = _page(_review(grid=True))
        articles = page.split("<article")[1:]
        self.assertIn("Adverse stop", page)
        self.assertTrue(articles)
        for article in articles:
            heading = article.split("<h2>")[1].split("</h2>")[0]
            show = "Standard stop" in heading and heading.startswith(("Original", "Confirmed"))
            self.assertEqual("Intraday stop fills" in article, show, heading)
        panel = _section(articles[0])
        text = " ".join(" ".join(_Page(panel).text).split())
        for label in ("opening at or below the stop", "session low", "slippage", "Reservations",
                      "Matched intraday stops", "Lower fills 1", "Other sales", "Resized 0", "Drawdown change",
                      "Net cash change", "USD"):
            self.assertIn(label, text)
        self.assertRegex(text, r"Net cash change · USD -[0-9,]+[.][0-9]{2}")
        self.assertRegex(text, r"Drawdown change [+][0-9.]+ pp")
        self.assertEqual(panel.count('aria-hidden="true"'), 2)

    def test_first_stop_reduces_the_later_reservation_by_one_share(self):
        # The next reservation falls from 48 to 47 shares, reducing the later gain.
        text = " ".join(" ".join(_Page(_section(_page(_review("resized")))).text).split())
        for label in ("Net cash change · USD -2,636.10", "Matched intraday stops · 1 -2,635.04",
                      "Other sales -1.06", "Resized 1"):
            self.assertIn(label, text)

    def test_gap_retains_the_opening_price_and_escapes_the_currency(self):
        case = _review("gap")["funded"]["scenarios"][0]
        panel = _stop_fill_panel(case, "original", "USD<img>")
        self.assertNotIn("<img>", panel)
        self.assertIn("USD&lt;img&gt;", panel)
        self.assertIn("Lower fills 0", panel)
        self.assertIn("No change", panel)
        self.assertNotIn(case["original"]["ledger_id"], panel)

    def test_incomplete_accounts_withhold_changes_even_after_a_sale(self):
        for mode in ("pending", "halted"):
            with self.subTest(mode=mode):
                panel = _section(_page(_review(mode)))
                self.assertIn("Comparison incomplete", panel)
                self.assertIn("Completed sales", panel)
                for label in ("Net cash change", "Drawdown change", "No change", "mark-axis"):
                    self.assertNotIn(label, panel)

    def test_changed_comparison_rejected_before_display(self):
        report = _review()
        scenarios = report["funded"]["scenarios"]
        review = scenarios[0].pop("stop_fill_review")
        with self.assertRaises(ValueError):
            _page(report)
        scenarios[0]["stop_fill_review"] = review
        review["confirmed"]["bridge"]["direct"]["net_change"] = "0"
        with self.assertRaises(ValueError):
            _page(report)
