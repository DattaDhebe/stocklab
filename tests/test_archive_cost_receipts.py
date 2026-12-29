"""Replayed sales must belong to the expected listing, decision and cost schedule."""

import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import archive, economics, stop_study
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.snapshot import capture, evaluate
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_snapshot_diagnostics import population


class ArchiveCostReceiptTests(unittest.TestCase):
    def test_stress_case_needs_the_execution_record_even_when_both_fee_bills_are_zero(self):
        tape = Tape()
        tape.cost_bps = 0
        tape.edit(5, close=100.15)
        signal, period = tape.sessions[199], tape.sessions[200:]
        normal = economics._terms(tape, 0, 100000)
        stress = replace(normal, multiple=2)
        plans = tape.capture(limit=1)["choices"]
        ordinary = economics._fill(tape, plans[0], signal, period, normal)
        self.assertGreater(ordinary.profit, 0)
        self.assertLess(economics._fill(tape, plans[0], signal, period, stress).profit, 0)
        ledger = economics._IndependentSlots(stress)
        with (patch.object(economics, "_fill", return_value=replace(ordinary, _receipt=None)),
              self.assertRaises(ValueError)):
            ledger.settle(tape, signal, period, economics._control_sets(tape.rows, signal), plans)
        self.assertEqual(ledger.cash, [])
        self.assertTrue(all(book == economics._Stats() for book in ledger.books.values()))

    def test_ordinary_sale_cannot_replace_a_stressed_loss_in_either_review(self):
        data = fixture()
        day = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), day, None).market()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "selection.json"
            capture(market.at(199).market(), path, limit=1, economic=True)
            before = path.read_bytes()

            def ordinary_only(view, plan, signal, period, terms):
                return economics._fill(view, plan, signal, period, replace(terms, multiple=1))

            for review, source in ((evaluate, path), (archive.review_archive, [path])):
                with self.subTest(review=review.__name__):
                    result = review(market, source)
                    self.assertEqual(result["normal"]["picks"]["wins"], 1)
                    self.assertEqual(result["doubled"]["picks"]["completed"], 1)
                    self.assertEqual(result["doubled"]["picks"]["wins"], 0)
                    with patch.object(archive, "_fill", ordinary_only), self.assertRaises(ValueError):
                        review(market, source)
                    self.assertEqual(path.read_bytes(), before)

    def test_unselected_control_receipts_are_checked_before_any_count_changes(self):
        tape = Tape(names=("A", "B"))
        day, period = tape.sessions[199], tape.sessions[200:]
        settings = {"cost_bps": 20, "capital": 100000, "limit": 1}
        plans = tape.capture(limit=2)["choices"]
        for multiple in (1, 2):
            terms = economics._terms(tape, 20, 100000, multiple)
            first, second = [economics._fill(tape, plan, day, period, terms) for plan in plans]
            wrong_cost = economics._fill(tape, plans[1], day, period, replace(terms, multiple=3 - multiple))
            earlier = economics._fill(tape, plans[1], tape.sessions[198], tape.sessions[199:204], terms)
            notice = economics._fill(tape, plans[1], day, period, terms, notice_dates={period[1]})
            compact = replace(second, _receipt=None, _amounts=None)
            for fault, other in (("wrong costs", wrong_cost), ("wrong ticker", first), ("wrong policy", notice),
                                 ("wrong dates", earlier), ("missing receipt", replace(second, _receipt=None)),
                                 ("compact", compact)):
                with self.subTest(multiple=multiple, fault=fault):
                    case = archive._Comparison(tape, settings, multiple)
                    with patch.object(archive, "_fill", side_effect=[first, other]), self.assertRaises(ValueError):
                        case.score(tape, day, period, tape.rows, [first.report()])
                    self.assertEqual(case.picks, economics._Stats())
                    self.assertEqual(case.pool, economics._Stats())
                    self.assertEqual(case.benchmark, [])

    def test_missing_costs_remain_unresolved_in_both_populations(self):
        tape = Tape(names=("A", "B"))
        tape.cost_bps = None
        day, period = tape.sessions[199], tape.sessions[200:]
        original = economics.evaluate_choices(tape, tape.capture(limit=1))["outcomes"]
        for multiple in (1, 2):
            case = archive._Comparison(tape, {"cost_bps": None, "capital": 100000, "limit": 1}, multiple)
            case.score(tape, day, period, tape.rows, original)
            report = case.report(0, 0, tape.benchmark)
            for group, count in (("picks", 1), ("eligible_pool", 2)):
                summary = report[group]
                self.assertEqual(summary["signals"], count)
                self.assertEqual(summary["unresolved"], count)
                self.assertEqual(summary["completed"], 0)
                self.assertIsNone(summary["hit_rate_pct"])


class StopStudyCostReceiptTests(unittest.TestCase):
    def test_rejected_second_fill_does_not_advance_training_or_skip_the_retry(self):
        data = population(2)
        day = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), day, None).market()
        baseline = stop_study._History()
        expected = baseline.extend(market, 100000)
        self.assertEqual(len(baseline.records), 2)
        second = market.candidates(market.lookback - 1)[1]["ticker"]

        for fault in ("wrong costs", "wrong policy", "missing receipt", "compact"):
            def substitute(view, plan, signal, period, terms, *, vintage, fault=fault):
                if plan["ticker"] != second:
                    return economics._fill(view, plan, signal, period, terms, vintage=vintage)
                if fault == "wrong costs":
                    terms = replace(terms, multiple=2)
                notice = {period[1]} if fault == "wrong policy" else None
                fill = economics._fill(view, plan, signal, period, terms, vintage=vintage, notice_dates=notice)
                if fault == "missing receipt":
                    return replace(fill, _receipt=None)
                if fault == "compact":
                    return replace(fill, _receipt=None, _amounts=None)
                return fill

            with self.subTest(fault=fault):
                history = stop_study._History()
                with patch.object(stop_study, "_fill", substitute), self.assertRaises(ValueError):
                    history.extend(market, 100000)
                self.assertFalse(history.counts)
                self.assertFalse(history.gaps)
                self.assertFalse(history.records)
                self.assertEqual(history.extend(market, 100000), expected)
                self.assertEqual(history.records, baseline.records)
