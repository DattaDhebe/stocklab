"""Exercise the offline dashboard command on fictional venues and dated evidence."""

import json
import unittest
from contextlib import chdir
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.demo import DEMO_MARKETS
from tests.test_evidence import fixture


class _Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.text = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cli = parser()

    def command(self, *args):
        return run(self.cli.parse_args(list(map(str, args))))

    def dashboard(self, *args):
        result = self.command("dashboard", *args)
        json.dumps(result, allow_nan=False)
        self.assertIs(result["verified_accuracy"], False)
        self.assertEqual(result["data_kind"], "synthetic_or_mixed")
        return result

    def assert_stats(self, summary, book, completed, comparison):
        for key in ("total_return_pct", "max_drawdown_pct", "hit_rate_pct", "complete_windows",
                    "wins", "wilson_95_pct"):
            self.assertEqual(summary[key], book[key], key)
        self.assertEqual(summary["completed"], book[completed])
        self.assertEqual(summary["matched_windows"], comparison["matched_windows"] if comparison else None)

    def assert_offline(self, text):
        page = _Page(text)
        ids = [attrs["id"] for _, attrs in page.tags if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        for tag, attrs in page.tags:
            self.assertNotIn(tag, {"script", "iframe", "object", "embed", "link", "a"})
            if tag == "svg":
                self.assertEqual(attrs.get("role"), "img")
                self.assertTrue(attrs.get("aria-labelledby"))
                for label in attrs["aria-labelledby"].split():
                    self.assertIn(label, ids)
            for name, value in attrs.items():
                self.assertFalse(name.startswith("on"), name)
                if name in {"src", "href", "xlink:href"}:
                    self.assertTrue(value.startswith("#"), value)
        self.assertNotRegex(text.lower(), r"@import\b|url\(\s*['\"]?(?:https?:|//)")
        return page

    def test_default_demo_writes_one_offline_html_with_labeled_cost_controls(self):
        with chdir(self.root):
            result = self.dashboard("--demo", "us")
            output = Path(result["output"]).resolve()
        self.assertEqual(output, self.root.resolve() / "stocklab.html")
        self.assertEqual(list(self.root.resolve().iterdir()), [output])
        self.assertEqual(result["benchmark"], DEMO_MARKETS["us"])
        self.assertEqual(result["windows"], 50)
        page = self.assert_offline(output.read_text(encoding="utf-8"))
        self.assertIn("synthetic", " ".join(page.text).lower())
        self.assertEqual(sum(tag == "svg" for tag, _ in page.tags), 2)
        radios = [attrs for tag, attrs in page.tags if tag == "input" and attrs.get("type") == "radio"]
        self.assertGreaterEqual(len(radios), 2)
        labels = {attrs.get("for") for tag, attrs in page.tags if tag == "label"}
        for radio in radios:
            self.assertIn(radio["id"], labels)
            self.assertNotIn("disabled", radio)
            self.assertNotEqual(radio.get("tabindex"), "-1")
        for group in {radio["name"] for radio in radios}:
            members = [r for r in radios if r["name"] == group]
            self.assertGreaterEqual(len(members), 2)
            self.assertEqual(sum("checked" in r for r in members), 1)

    def test_international_demos_export_described_standalone_svg(self):
        ns = "{http://www.w3.org/2000/svg}"
        for market in ("india", "uk", "japan"):
            with self.subTest(market=market):
                output = self.root / f"{market} chart.svg"
                result = self.dashboard("--demo", market, "--output", output)
                self.assertEqual(Path(result["output"]), output)
                self.assertEqual(result["benchmark"], DEMO_MARKETS[market])
                text = output.read_text(encoding="utf-8")
                self.assert_offline(text)
                svg = ElementTree.fromstring(text)
                self.assertEqual(svg.tag, ns + "svg")
                for tag in ("title", "desc"):
                    self.assertTrue(svg.findtext(ns + tag, "").strip())
                self.assertIn(DEMO_MARKETS[market], svg.findtext(ns + "desc"))
                self.assertIn("synthetic", " ".join(svg.itertext()).lower())

    def test_csv_uses_the_same_three_slots_and_round_trip_costs_as_backtest(self):
        source = self.root / "fictional.csv"
        info = self.command("demo", "--market", "us", "--output", source)
        inputs = ["--data", source, "--as-of", info["last_date"], "--selector", "full"]
        for fee, index in ((20, info["benchmark"]), (17.25, None)):
            with self.subTest(fee=fee):
                args = inputs + (["--benchmark", index] if index else [])
                costs = [] if fee == 20 else ["--cost-bps", fee]
                result = self.dashboard(*args, *costs, "--output", self.root / f"cost-{fee}.html")
                self.assertEqual(result["benchmark"], index)
                for name, rate in (("normal", fee), ("doubled", 2 * fee)):
                    expected = self.command("backtest", *args, "--cost-bps", rate)
                    self.assertEqual(result["windows"], expected["windows"])
                    self.assert_stats(result[name], expected["picks"], "resolved_trades", expected["vs_benchmark"])

    def test_venue_costs_and_missing_windows_match_economic_accounts(self):
        data = fixture("XLON", "Europe/London", "GBP", unit_scale=.01, count=215)
        source = self.root / "fictional.evidence.json"
        args = ["--evidence", source, "--as-of", data["sessions"][-1]["date"], "--capital", 50000]
        for incomplete in (False, True):
            if incomplete:
                data["bars"][2 * 209]["volume"] = 1  # Insufficient exit volume in window two.
                data["bars"].pop()  # No final index price in window three.
            source.write_text(json.dumps(data), encoding="utf-8")
            output = self.root / f"evidence-{incomplete}.html"
            result = self.dashboard(*args, "--output", output)
            expected = self.command("compare-strategies", *args)
            self.assertEqual(result["benchmark"], data["benchmark"])
            self.assertEqual(result["windows"], 3)
            page = self.assert_offline(output.read_text(encoding="utf-8"))
            chart_text = " ".join(page.text).lower()
            self.assertIn("gaps shown" if incomplete else "cumulative net return", chart_text)
            if incomplete:
                self.assertNotIn("cumulative net return", chart_text)
            for name in ("normal", "doubled"):
                summary, account = result[name], expected[name]
                self.assert_stats(summary, account["top_3"], "completed", account["comparisons"]["top_3"]["benchmark"])
                self.assertEqual(summary["matched_windows"], 1 if incomplete else 3)
                self.assertEqual(summary["total_return_pct"] is None, incomplete)
                self.assertEqual(summary["max_drawdown_pct"] is None, incomplete)

    def test_single_window_missing_index_does_not_draw_an_invented_continuous_area(self):
        data = fixture(count=205)
        data["bars"].pop()
        data.update(buy_tax_bps=123, sell_tax_bps=456)
        source = self.root / "cutoff.evidence.json"
        source.write_text(json.dumps(data), encoding="utf-8")
        output = self.root / "cutoff.html"
        result = self.dashboard("--evidence", source, "--as-of", "2026-01-01", "--capital", 50000,
                                "--output", output)
        self.assertEqual(result["windows"], 1)
        html = output.read_text(encoding="utf-8")
        self.assertNotIn('fill="url(#normal-glow)"', html)
        for value in ("No session on the requested cutoff", "123 bp", "456 bp", "50,000", "legacy",
                      "Window end " + data["sessions"][-1]["date"]):
            self.assertIn(value, html)

    def test_insufficient_history_never_displays_a_zero_return_as_performance(self):
        output = self.root / "short.html"
        result = self.dashboard("--demo", "us", "--as-of", "2024-06-03", "--output", output)
        self.assertEqual(result["windows"], 0)
        for name in ("normal", "doubled"):
            self.assertEqual(result[name]["completed"], 0)
            for key in ("total_return_pct", "max_drawdown_pct", "hit_rate_pct"):
                self.assertIsNone(result[name][key])
        page = self.assert_offline(output.read_text(encoding="utf-8"))
        self.assertRegex(" ".join(page.text).lower(), r"insufficient|need|too short|not enough|no complete")

    def test_exclusive_output_and_invalid_options_never_create_a_report(self):
        source = self.root / "fictional.csv"
        info = self.command("demo", "--output", source)
        dated = ["--data", source, "--as-of", info["last_date"]]
        for extension in ("html", "svg"):
            existing = self.root / f"kept.{extension}"
            existing.write_bytes(b"keep this")
            with self.assertRaises((FileExistsError, ValueError)):
                self.command("dashboard", *dated, "--output", existing)
            self.assertEqual(existing.read_bytes(), b"keep this")
        for args in (["--data", source], [*dated, "--capital", 50000], [*dated, "--cost-bps", 500.01],
                     [*dated, "--cost-bps", "nan"], ["--demo", "us", "--benchmark", "INDEX:OTHER"]):
            destination = self.root / "invalid.html"
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.command("dashboard", *args, "--output", destination)
            self.assertFalse(destination.exists())
        destination = self.root / "invalid.csv"
        with self.assertRaises(ValueError):
            self.command("dashboard", *dated, "--output", destination)
        self.assertFalse(destination.exists())
