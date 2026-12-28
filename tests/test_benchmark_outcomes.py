"""Trace missing entries and incomplete exits through independent benchmark books."""

import unittest
from xml.etree import ElementTree

from stock_pick_lab.archive import _summarize
from stock_pick_lab.dashboard import _scenario, _section
from stock_pick_lab.dashboard_chart import chart
from stock_pick_lab.economics import _fill, _Stats, _terms, compare_strategies
from stock_pick_lab.replay import backtest
from tests.test_economics import Tape as EconomicTape
from tests.test_replay import Tape as CsvTape


def mixed(economic):
    tape = EconomicTape(n=25) if economic else CsvTape(25, benchmark="INDEX:X")
    key = "XNAS:A" if economic else "NSE:A"
    del tape.series[key][tape.sessions[200]]  # No opening evidence.
    if economic:
        tape.edit(6, open=101)  # Known refusal.
    else:
        tape.bar(5, opening=89, low=89)
    del tape.series[key][tape.sessions[212]]  # Entered, then lost the price path.
    original = tape.candidates
    tape.candidates = lambda i: [] if i == 214 else original(i)  # No signal.
    if economic:
        tape.context = lambda: {"currency": "USD"}
        report = compare_strategies(tape, include_series=True)
        return _scenario(report, "normal", 100000)
    return _scenario(backtest(tape, include_series=True), "normal")


class BenchmarkOutcomeTests(unittest.TestCase):
    def test_missing_observations_never_become_cash_or_confirmed_refusals(self):
        for economic in (False, True):
            with self.subTest(economic=economic):
                data = mixed(economic)
                summary = data["summary"]
                self.assertEqual(summary["selected"], 4)
                self.assertEqual(summary["completed"], 1)
                self.assertEqual(summary["unfilled"], 1)
                self.assertEqual(summary["skipped"], 0)
                self.assertEqual(summary["abstentions"], 1)
                self.assertEqual(summary["unresolved"], 2)
                self.assertEqual(summary["unresolved_before_entry"], 1)
                self.assertEqual(summary["unresolved_after_entry"], 1)
                self.assertEqual(summary["matched_windows"], 3)
                self.assertIsNone(summary["total_return_pct"])
                self.assertIsNone(summary["max_drawdown_pct"])
                for arm in ("top_3", "eligible_pool"):
                    self.assertEqual(data["returns"][arm][:4], [None, 0, None, 0])
                    self.assertLess(data["returns"][arm][4], 0)
                    self.assertEqual(data["books"][arm]["unresolved_before_entry"], 1)
                    self.assertEqual(data["books"][arm]["unresolved_after_entry"], 1)

    def test_html_and_svg_show_the_same_outcome_counts(self):
        context = {"exchange": "XNAS", "data_kind": "synthetic_or_mixed", "benchmark": "INDEX:M", "warnings": []}
        for economic in (False, True):
            with self.subTest(economic=economic):
                data = mixed(economic)
                html = _section("normal", data, context)
                table = html.split('<table aria-label="Trade outcomes">')[1].split("</table>")[0]
                self.assertIn("Unknown before entry", table)
                self.assertIn("Unknown after entry", table)
                self.assertNotIn("Benchmark", table)
                self.assertNotIn("Cash", table)
                self.assertIn("Eligible pool", table)
                self.assertEqual("Trend" in table, economic)
                self.assertIn('<th scope="row">Top three</th><td>4</td><td>1</td><td>1</td><td>0</td>'
                              '<td>1</td><td>1</td><td>1</td>', table)
                description = ElementTree.fromstring(chart(data, context, "normal")).findtext("{*}desc")
                self.assertIn("1 unfilled", description)
                self.assertIn("1 unresolved before entry", description)
                self.assertIn("1 unresolved after entry", description)

    def test_known_opening_and_missing_exit_can_change_roles_under_stress(self):
        tape = EconomicTape()
        tape.edit(1, open=100.43)
        del tape.series["XNAS:A"][tape.sessions[-1]]
        tape.context = lambda: {"currency": "USD"}
        report = compare_strategies(tape, include_series=True)
        base, stress = (_scenario(report, key, 100000)["summary"] for key in ("normal", "doubled"))
        self.assertEqual((base["unfilled"], base["unresolved_after_entry"]), (0, 1))
        self.assertEqual((stress["unfilled"], stress["unresolved_after_entry"]), (1, 0))
        self.assertIsNone(base["total_return_pct"])
        self.assertEqual(stress["total_return_pct"], 0)
        self.assertEqual((base["matched_windows"], stress["matched_windows"]), (0, 1))

    def test_archived_observations_distinguish_unknown_entry_from_unexpired_orders(self):
        tape = EconomicTape()
        tape.edit(1, volume=0)
        choices = tape.capture()
        terms = _terms(tape, None, 100000)
        signal, *period = tape.sessions[-6:]
        fill = _fill(tape, choices["choices"][0], signal, tuple(period), terms)
        stats = _Stats()
        stats.add([fill], 1)
        summary = _summarize(stats, 2)
        self.assertEqual(summary["pending"], 2)
        self.assertEqual(summary["unfilled"], 0)
        self.assertEqual(summary["unresolved_before_entry"], 1)
        self.assertEqual(summary["unresolved_after_entry"], 0)
        self.assertEqual(summary["signals"], 3)
