"""The compact benchmark view reflows the existing graph and statistics."""

import re
import unittest
from datetime import date
from xml.etree import ElementTree

from stock_pick_lab.dashboard import _html, _simulate
from stock_pick_lab.dashboard_chart import chart, percent
from stock_pick_lab.demo import DEMO_MARKETS, _generate
from stock_pick_lab.research import Market
from tests.test_dashboard import _Page
from tests.test_economics import Tape


def embedded(page):
    return [ElementTree.fromstring(svg) for svg in re.findall(r"<svg .*?</svg>", page, re.DOTALL)]


class MobileDashboardTests(unittest.TestCase):
    def test_one_plot_per_scenario_and_the_same_observations_as_standalone(self):
        market = Market(list(_generate("us")), date(2025, 12, 31), DEMO_MARKETS["us"])
        context = market.context()
        scenarios = _simulate(market, None, None)
        html = _html(scenarios, context, False, market.selector)
        self.assertNotIn("min-width:820px", html)
        self.assertNotIn(".figure{overflow:auto", html)
        self.assertIn(".compact{display:none}", html)
        self.assertIn(".wide{display:none}", html)
        graphs = embedded(html)
        self.assertEqual(len(graphs), 2)
        for (key, data), graph in zip(scenarios.items(), graphs, strict=True):
            svg = chart(data, context, key)
            self.assertNotIn("compact", svg)
            original = ElementTree.fromstring(svg)
            self.assertEqual(graph.attrib, original.attrib)
            paths = ".//{*}path[@stroke-linejoin='round']"
            curves = graph.findall(paths)
            self.assertEqual(len(curves), 3)
            self.assertEqual([el.attrib for el in curves], [el.attrib for el in original.findall(paths)])
            self.assertEqual(graph.findtext("{*}desc"), original.findtext("{*}desc"))
            compact = graph.find("{*}g[@class='compact']")
            self.assertEqual(len(compact.findall("{*}text")), 2)
            section = html.split(f'<section class="{key}">')[1].split("</section>")[0]
            stats = section.split("</svg>")[1].split('<div class="panel">')[0]
            summary = data["summary"]
            self.assertIn(percent(summary["total_return_pct"], signed=True), stats)
            self.assertIn(percent(summary["max_drawdown_pct"]), stats)
            self.assertIn(f'{summary["wins"]} / {summary["completed"]}', stats)
            self.assertIn("95% Wilson", stats)
            self.assertIn(data["cost_label"], stats)

    def test_no_benchmark_no_history_and_missing_returns_are_explicit(self):
        for count in (0, 5):
            tape = Tape(n=count)
            tape.benchmark = None
            if count:
                del tape.series["XNAS:A"][tape.sessions[-1]]
            data = _simulate(tape, None, None)
            context = {"exchange": "XNAS", "benchmark": None, "warnings": [], "min_turnover": 0,
                       "as_of": str(tape.sessions[-1]), "data_kind": "user_supplied_unverified"}
            html = _html(data, context, False, "legacy")
            self.assertEqual(len(embedded(html)), 2)
            ids = [attrs["id"] for _, attrs in _Page(html).tags if "id" in attrs]
            self.assertEqual(len(ids), len(set(ids)))
            for block in html.split('<div class="figure"')[1:]:
                mobile = block.split("</svg>")[1].split('<div class="panel">')[0]
                self.assertIn("No resolved trades", mobile)
                self.assertIn("—", mobile)
                self.assertNotIn("0.00%", mobile)
                self.assertIn("No complete observations", block)
