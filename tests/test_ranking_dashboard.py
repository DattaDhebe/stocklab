"""Offline comparison of archived picks on fictional decision dates."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.forecasts import _PLAN, _VERSION
from stock_pick_lab.ranking import review_ranking
from stock_pick_lab.ranking_dashboard import write_ranking_dashboard
from tests.test_dashboard import _Page
from tests.test_ranking import example, unknown


def archived_receipts(first):
    for key, net in (("control", 0), ("model", 20)):
        first[key]["observed"] = {
            "sales": 1, "unknown": 1, "wins": int(net > 0), "win_pct": 100 if net else 0,
            "win_bounds_pct": [50, 100] if net else [0, 50],
            "rises": None, "rise_pct": None, "rise_bounds_pct": None, "settled_income": None,
            "net_cash": net, "pre_fee_cash": net + 10, "charges": 10, "mean_net_cash": net,
            "profit_factor": None, "unknown_cash_floor": -net, "unknown_cash_floor_exact": str(-net),
        }
    first["difference"]["sensitivity"] = {
        "shared_unknown": 0, "first_only_unknown": 1, "second_only_unknown": 1,
        "known_win_gap": 1, "win_gap_bounds": [0, 2], "known_cash_gap": 20,
        "unknown_cash_floor": -20, "unknown_cash_floor_exact": "-20",
    }


class RankingDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "review.html"

    def review(self, trial):
        manifest = self.path.with_suffix(".json")
        manifest.write_text(json.dumps(trial), encoding="utf-8")
        return review_ranking(manifest)

    def render(self, trial):
        write_ranking_dashboard(self.review(trial), self.path)
        page = _Page(self.path.read_text(encoding="utf-8"))
        return " ".join(" ".join(page.text).split())

    def test_same_dates_compare_first_against_control_and_pool(self):
        text = self.render(example())
        for label in ("XNAS", "synthetic", "First pick", "Up to three", "Normal fees", "80% net win hypothesis",
                      "Doubled fees", "Eligible pool", "Net cash", "minor units", "Win rate",
                      "2023", "2025", "Model minus control", "Shared picks", "5 of 5"):
            self.assertIn(label, text)
        # The second date has fewer listings. All dates carry equal weight.
        for value in ("+0.75%", "+5.50%", "+3.12%", "-4.75 pp", "-47.50", "-0.25%"):
            self.assertIn(value, text)

    def test_pending_keeps_full_estimates_separate_from_sold_dates(self):
        trial = example()
        for row in trial["rows"][-2:]:
            unknown(row, "pending")
            row["maturity"] = "2025-02-13"
        text = self.render(trial)
        self.assertIn("Unavailable", text)
        self.assertIn("Pending 2", text)
        self.assertIn("Paired sales only", text)
        self.assertIn("1 of 2 dates", text)
        self.assertIn("+2.00 pp", text)
        self.assertNotIn("-4.75 pp", text)

    def test_archived_cash_thresholds_and_wins_without_invented_price_rises(self):
        trial = example()
        for row in trial["rows"][-2:]:
            unknown(row, "pending")
            row["maturity"] = "2025-02-13"
        report = self.review(trial)
        archived_receipts(report["overall"]["base"]["top_1"])
        write_ranking_dashboard(report, self.path)
        html = self.path.read_text(encoding="utf-8")
        self.assertIn('<details class="sales"><summary>Individual sales and missing outcomes', html)
        text = " ".join(" ".join(_Page(html).text).split())
        for label in ("Control Model", "Net wins 0 of 1", "Possible win rate 0.00% to 50.00% 50.00% to 100.00%",
                      "Recorded net 0.00 +20.00", "Profit factor Unavailable Unavailable",
                      "Missing net must exceed 0.00 -20.00", "Known win count gap +1", "Possible gap 0 to +2",
                      "Known cash gap +20.00", "Unmatched net gap must exceed -20.00"):
            self.assertIn(label, text)
        self.assertNotIn("Price rises", text)
        self.assertNotIn("Settled income", text)

    def test_legacy_report_omits_optional_sales(self):
        report = self.review(example())
        for key in ("base", "double"):
            for depth in ("top_1", "top_3"):
                picks = report["overall"][key][depth]
                for arm in ("control", "model"):
                    picks[arm].pop("observed", None)
                picks["difference"].pop("sensitivity", None)
        write_ranking_dashboard(report, self.path)
        html = self.path.read_text(encoding="utf-8")
        self.assertNotIn("Individual sales and missing outcomes", html)

    def test_shared_unresolved_sale_keeps_cash_gap_but_suppresses_return(self):
        trial = example()
        unknown(trial["rows"][1])
        text = self.render(trial)
        three = text.split("Up to three picks")[1].split("By decision year")[0]
        self.assertIn("Model 1 of 2 Unavailable Unavailable 1 of 2 dates", three)
        self.assertIn("Model minus control 1 of 2 Unavailable 0.00 2 of 2 dates", three)
        self.assertIn("Eligible pool 1 of 2 Unavailable", three)
        self.assertIn("Unresolved 1", three)

    def test_reject_full_return_with_partial_pool_coverage(self):
        report = self.review(example())
        report["overall"]["base"]["pool"]["complete_dates"] = 1
        with self.assertRaises(ValueError):
            write_ranking_dashboard(report, self.path)
        self.assertFalse(self.path.exists())

    def test_tiny_gains_and_return_intervals_keep_percentage_point_units(self):
        trial = example()
        trial["rows"] = trial["rows"][:3]
        for row in trial["rows"]:
            row.update(outlay=100_000_000, proceeds=100_000_010 + int(row["rank"] == 1))
        text = self.render(trial)
        self.assertIn("+1e-06%", text)
        self.assertIn("+1e-06 pp", text)
        self.assertIn("95% return interval unavailable", text)

    def test_invalid_amounts_cannot_enter_markup(self):
        report = self.review(example())
        for amount in (float("inf"), float("-inf"), float("nan"), True, '<script>'):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                report["overall"]["double"]["top_1"]["difference"]["mean_net_cash"] = amount
                write_ranking_dashboard(report, self.path)
        self.assertFalse(self.path.exists())

    def test_empty_archive(self):
        text = self.render({**example(), "rows": []})
        self.assertIn("No decision dates", text)
        self.assertNotIn("0.00%", text)

    def test_legacy_index_keeps_ordering_without_picks(self):
        text = self.render(example("INDEX"))
        self.assertIn("INDEX", text)
        self.assertIn("Ordering", text)
        self.assertIn("50.00%", text)
        self.assertNotIn("Paired sales only", text)

    def test_aggregate_only_escaped_offline_and_labeled(self):
        report = self.review(example())
        payload = '<script src="//bad">evil</script>'
        report.update(exchange=payload, as_of=payload, kind=payload)
        report["years"][payload] = report["years"].pop("2023")
        write_ranking_dashboard(report, self.path)
        html = self.path.read_text(encoding="utf-8")
        self.assertIn("&lt;script", html)
        self.assertIn("default-src 'none'", html)
        for word in (payload, "XNAS:001", "Company-1", "fixed-v1", "candidate-v1",
                     "baseline-v1", report["input_id"], report["selection_id"], str(self.path), "@import", "url("):
            self.assertNotIn(word, html)
        tags = _Page(html).tags
        self.assertEqual(sum(tag == "table" for tag, _ in tags),
                         sum(tag == "caption" for tag, _ in tags))
        for tag, attrs in tags:
            self.assertNotIn(tag, {"script", "iframe", "object", "embed", "link", "img"})
            self.assertFalse({"src", "href"} & attrs.keys())
            if tag == "th":
                self.assertIn(attrs.get("scope"), ("row", "col"))

    def test_refuse_overwrite_invalid_report_and_forecast_book(self):
        report = self.review(example())
        with self.assertRaises(ValueError):
            write_ranking_dashboard(report, self.path.with_suffix(".txt"))
        with self.assertRaises(ValueError):
            write_ranking_dashboard({}, self.path)
        self.assertFalse(self.path.exists())
        self.path.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            write_ranking_dashboard(report, self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "keep")
        plan = {"format": 1, "experiment": _VERSION}
        (self.path.parent / _PLAN).write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "forecast book"):
            write_ranking_dashboard(report, self.path.with_name("new.html"))
