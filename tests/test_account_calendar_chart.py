"""Yearly account marks and realized sale results on the selected account."""

import unittest

from stock_pick_lab.order_dashboard import _page
from tests.test_dashboard import _Page
from tests.test_evidence import fixture
from tests.test_funded_cutoff import run_books
from tests.test_horizon_funding import market
from tests.test_order_dashboard import _report


def _year_end(mode="closed"):
    # The Dec 31 marked gain exceeds the net gain at the Jan 13 sale.
    data = fixture(count=280)
    data["bars"][2 * 258].update(close=127.6, high=127.8)
    if mode == "halted":
        data["bars"][2 * 259]["received_at"] = data["sessions"][260]["open"]
    view = market(data, 258 if mode == "pending" else -1)
    return {"context": view.context(), "funded": run_books(view, (252,), order_review=True)}


def _panel(html):
    return html.split('<section class="account-calendar">', 1)[1].split("</section>", 1)[0]


class AccountCalendarChartTests(unittest.TestCase):
    def test_legacy_omission_and_malformed_calendar_are_distinct(self):
        self.assertNotIn("Account by calendar year", _page(_report(detail=0)))
        report = _year_end()
        book = report["funded"]["scenarios"][0]["confirmed"]
        book["calendar"]["years"][0]["return_pct"] += 1
        with self.assertRaises(ValueError):
            _page(report)

    def test_new_year_keeps_the_holding_and_shows_both_signs_in_the_sale_year(self):
        html = _page(_year_end())
        panels = html.split("<article")[1:]
        self.assertTrue(all(p.count("Account by calendar year") == 1 for p in panels))
        panel = _panel(panels[0])
        text = " ".join(" ".join(_Page(panel).text).split())
        for value in ("2025-12-23 to 2025-12-31", "2026-01-01 to 2026-01-13", "100,165.96", "100,083.72",
                      "Return -0.08%", "Drawdown 0.13%", "Equity change -82.24", "Realized net +83.72",
                      "Open P&L change -165.96", "Sales 1", "Price rises 1", "Net wins 1", "Charges 16.93",
                      "Bought in prior years 1", "Open positions 1", "2026-Q1", "Net without it 0.00"):
            self.assertIn(value, text)
        self.assertNotIn("+83.72", _panel(panels[-1]))
        self.assertEqual(panel.count('aria-hidden="true"'), 6)
        self.assertIn("left:0.00000%;width:50.00000%", panel)
        self.assertIn("left:50.00000%;width:50.00000%", panel)
        self.assertNotIn("accuracy", text.lower())

    def test_incomplete_history_shows_only_observed_marks(self):
        for mode in ("pending", "halted"):
            with self.subTest(mode=mode):
                panel = _panel(_page(_year_end(mode)))
                self.assertIn("Observed closes only", panel)
                self.assertIn("2025-12-31", panel)
                self.assertNotIn("2026-", panel)
                self.assertNotIn("Best sale quarter", panel)
                self.assertNotIn("Net without it", panel)
