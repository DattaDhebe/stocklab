"""Aggregate close-time rankings stay readable without exposing the raw selections."""

import unittest
from copy import deepcopy
from datetime import date
from fractions import Fraction

from stock_pick_lab.order_dashboard import _page
from stock_pick_lab.paired_dashboard import render_paired_orders
from stock_pick_lab.paired_orders import PairedOrders
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def sample():
    def result(depth):
        arm = {"selected_places": 4 * depth, "empty_dates": 0, "completed": 4 * depth, "unfilled": 0,
               "unresolved": 0, "sale_dates": 4, "return_dates": 4, "cash_dates": 4,
               "mean_net_cash": -1.25, "mean_win_pct": 50}
        difference = {"cash_dates": 4, "mean_net_cash": 5.50, "mean_win_pp": 25}
        data = {"dates": 4, "changed_dates": 2 if depth == 1 else 3, "membership_changed_dates": 2,
                "common_places": 4 * depth - 2, "price": arm,
                "order": dict(arm, mean_net_cash=4.25, mean_win_pct=75), "difference": difference,
                "paired_sales": {"dates": 4, "difference": dict(difference)}}
        return {"overall": data, "by_signal_year": {}, "limitations": ["HIDDEN_LIMIT"]}

    costs = {"top_1": result(1), "top_3": result(3)}
    period = {"normal": costs, "doubled": deepcopy(costs), "mature_dates": 5, "unscored_dates": 1,
              "missing_dates": 2, "pending_dates": 3, "open_dates": 0, "outside_calendar_dates": 0}
    horizon = {"released": period, "later": deepcopy(period), "withheld_dates": 1,
               "status": "insufficient_evidence", "details": [{"ticker": "HIDDEN_TICKER"}]}
    return {"currency": "USD", "before": "2025-01-01", "swing": horizon, "positional": deepcopy(horizon)}


def observed_sample():
    report = sample()
    metrics = report["swing"]["released"]["normal"]["top_1"]["overall"]
    for key, net in (("price", 4), ("order", 0)):
        observed = {
            "sales": 2, "unknown": 2, "wins": 1, "win_pct": 50, "win_bounds_pct": [25, 75],
            "rises": 1 if net else 2, "rise_pct": 50 if net else 100,
            "rise_bounds_pct": [25, 75] if net else [50, 100],
            "net_cash": net, "pre_fee_cash": net + 2, "charges": 2, "settled_income": 1,
            "mean_net_cash": net / 2, "profit_factor": 2 if net else 1, "unknown_cash_floor": -net,
        }
        metrics[key].update(completed=2, unresolved=2, sale_dates=2, return_dates=2, cash_dates=2,
                            mean_net_cash=None, mean_win_pct=None, observed=observed)
    metrics["paired_sales"] = {"dates": 2, "difference": {"mean_win_pp": 0}}
    metrics["difference"].update(mean_win_pp=None, mean_net_cash=None, cash_dates=3, sensitivity={
        "shared_unknown": 1, "first_only_unknown": 1, "second_only_unknown": 1,
        "known_win_gap": 0, "win_gap_bounds": [-1, 1], "known_cash_gap": -4, "unknown_cash_floor": 4,
    })
    return report, metrics


class PairedDashboardTests(unittest.TestCase):
    def test_individual_sales_separate_rises_wins_and_unknown_cash(self):
        report, _ = observed_sample()
        html = render_paired_orders(report)
        self.assertIn('<details class="sales"><summary>Individual sales and missing outcomes', html)
        text = " ".join(" ".join(_Page(html).text).split())
        for label in ("Net wins 1 of 2", "Possible win rate 25.00% to 75.00%", "Price rises 1 of 2",
                      "Possible rise rate 25.00% to 75.00% 50.00% to 100.00%", "Profit factor 2.00 1.00",
                      "Before fees +6.00 +2.00", "Fees 2.00 2.00", "Settled income +1.00 +1.00",
                      "Recorded net +4.00 0.00", "Net per sale +2.00 0.00",
                      "Missing net must exceed -4.00 0.00", "Shared unknowns 1",
                      "Known win count gap 0", "Possible gap -1 to +1", "Known cash gap -4.00",
                      "Unmatched net gap must exceed +4.00"):
            self.assertIn(label, text)
        self.assertNotIn("Individual sales and missing outcomes", render_paired_orders(sample()))

    def test_observed_fields_reject_unsafe_inconsistent_or_incomplete_reports(self):
        for field, bad in (("sales", True), ("unknown", 3), ("wins", 5), ("rise_pct", 101),
                           ("win_bounds_pct", [75, 25]), ("net_cash", "<svg>"), ("charges", float("nan")),
                           ("unknown_cash_floor", '<script>'), ("shared_unknown", 2),
                           ("win_gap_bounds", [-2, 2]), ("known_cash_gap", float("inf"))):
            report, data = observed_sample()
            observed = data["price"]["observed"]
            target = observed if field in observed else data["difference"]["sensitivity"]
            target[field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                render_paired_orders(report)
        report, data = observed_sample()
        del data["price"]["observed"]
        with self.assertRaises(ValueError):
            render_paired_orders(report)

    def test_shared_unknowns_cancel_and_fractional_cash_limit_stays_exact(self):
        report, data = observed_sample()
        data["price"]["observed"].update(net_cash=1 / 3, mean_net_cash=1 / 6, pre_fee_cash=7 / 3,
                                         unknown_cash_floor=-1 / 3, unknown_cash_floor_exact="-1/3")
        data["difference"].update(cash_dates=4, mean_net_cash=-1 / 12)
        gap = data["difference"]["sensitivity"]
        gap.update(shared_unknown=2, first_only_unknown=0, second_only_unknown=0, win_gap_bounds=[0, 0],
                   known_cash_gap=-1 / 3, unknown_cash_floor=None, unknown_cash_floor_exact=None)
        text = " ".join(" ".join(_Page(render_paired_orders(report)).text).split())
        self.assertIn("Missing net must exceed -1/3 0.00", text)
        self.assertIn("Possible gap 0 to 0", text)
        self.assertNotIn("Unmatched net gap must exceed", text)
        for bad in ("1/3", "-1/3<script>", "0/0"):
            data["price"]["observed"]["unknown_cash_floor_exact"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                render_paired_orders(report)

    def test_aggregate_only_and_accessible_for_both_horizons_costs_and_depths(self):
        report = _report()
        self.assertNotIn("paired-orders", _page(report))
        report["paired_orders"] = sample()
        page = _page(report)
        for label in ("Price rank", "Order-aware", "Top 1", "Top 3", "Normal costs", "Doubled costs",
                      "Released", "Later", "15 sessions", "90 sessions", "5 mature", "1 unscored",
                      "2 missing", "3 pending", "1 withheld", "2025-01-01", "Insufficient evidence",
                      "+5.50", "+25.00 pp", "-1.25", "75.00%", "2 membership", "1 order only"):
            self.assertIn(label, page)
        fragment = render_paired_orders(report["paired_orders"])
        parsed = _Page(fragment)
        tags = [name for name, _ in parsed.tags]
        self.assertEqual(tags.count("caption"), 16)
        self.assertTrue(all(attrs["scope"] in ("row", "col") for tag, attrs in parsed.tags if tag == "th"))
        self.assertNotIn("article", tags)
        self.assertNotRegex(fragment, r"HIDDEN_|https?:|@import|url\(|<script|<img")

    def test_shared_unknown_hides_both_means_but_keeps_identifiable_cash_change(self):
        report = sample()
        metrics = report["swing"]["later"]["doubled"]["top_1"]["overall"]
        for arm in (metrics["price"], metrics["order"]):
            arm.update(completed=3, unresolved=1, sale_dates=3, return_dates=3, cash_dates=3,
                       mean_net_cash=None, mean_win_pct=None)
        metrics["difference"].update(mean_net_cash=-.000125, mean_win_pp=None)
        metrics["paired_sales"] = {"dates": 3, "difference": {"mean_win_pp": -25}}
        fragment = render_paired_orders(report)
        for label in ("Unavailable", "3/4", "4/4", "Shared unknown", "-0.000", "-25.00 pp"):
            self.assertIn(label, fragment)

    def test_no_compared_dates_does_not_create_a_zero_estimate(self):
        report = sample()
        period = report["swing"]["released"]
        period["unscored_dates"] = period["mature_dates"]
        for cost in ("normal", "doubled"):
            for row in period[cost].values():
                row["overall"] = {"dates": 0}
        self.assertIn("No compared dates", render_paired_orders(report))

    def test_annual_records_keep_empty_dates_and_shared_unknowns_separate(self):
        report = sample()
        score = PairedOrders()
        ticker = "XNAS:DEMO"
        sale = {"status": "completed", "net": Fraction(8), "principal": Fraction(100)}
        score.add(date(2021, 12, 23), [], [], {})
        score.add(date(2022, 1, 3), ["XNAS:OTHER"], [ticker], {
            "XNAS:OTHER": {"status": "unfilled", "net": None, "principal": None}, ticker: sale,
        })
        score.add(date(2022, 1, 4), [ticker], [ticker], {ticker: sale})
        score.add(date(2023, 3, 5), [ticker], [ticker], {
            ticker: {"status": "unresolved", "net": None, "principal": None},
        })
        row = report["swing"]["released"]["normal"]["top_1"] = score.report()
        panel = render_paired_orders(report)
        for label in ("By signal year", "2021 · 1 date", "2022 · 2 dates", "2023 · 1 date",
                      "Order-aware +8.00", "difference +4.00", "difference 0.00",
                      "Order-aware Unavailable", "Shared unknown"):
            self.assertIn(label, panel)
        self.assertNotIn(ticker, panel)
        row["by_signal_year"]["<svg>"] = row["by_signal_year"].pop("2022")
        with self.assertRaises(ValueError):
            render_paired_orders(report)

    def test_inconsistent_counts_and_unsafe_values_fail_closed(self):
        for field, value in (("currency", "<img>"), ("before", "2025-02-29"), ("status", "<b>"),
                             ("dates", True), ("changed_dates", 5), ("common_places", 8),
                             ("mean_win_pct", 115), ("mean_net_cash", float("nan")),
                             ("unresolved", -1), ("cash_dates", 3)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                report = sample()
                horizon = report["positional"]
                group = horizon["later"]["normal"]["top_1"]["overall"]
                target = next(d for d in (report, horizon, group, group["price"]) if field in d)
                target[field] = value
                render_paired_orders(report)

    def test_rejects_currency_disagreement_with_account(self):
        report = dict(_report(), paired_orders=sample())
        report["paired_orders"]["currency"] = "JPY"
        with self.assertRaises(ValueError):
            _page(report)
