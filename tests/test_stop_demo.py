"""Check fictional annual study inputs without fitting a model."""

import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _fill, _size, _terms
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.research import stop_distance
from stock_pick_lab.snapshot import capture, evaluate
from stock_pick_lab.stop_demo import write_stop_demo


class StopDemoTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_exclusive_deterministic_file_without_model_or_outcome_data(self):
        path = self.root / "annual.evidence.json"
        with self.assertRaises(ValueError):
            write_stop_demo(path, "unknown")
        self.assertFalse(path.exists())
        info = write_stop_demo(path, "us")
        self.assertEqual(list(self.root.iterdir()), [path])
        self.assertTrue(info["synthetic"])
        self.assertEqual(info["evidence"], str(path))
        self.assertEqual((info["base"], info["holdout_start"]), ("2024-12-31", "2026-01-01"))
        self.assertEqual((info["windows"], info["selector"]), (6, "full"))
        raw = path.read_bytes()
        with self.assertRaises(FileExistsError):
            write_stop_demo(path, "india")
        self.assertEqual(path.read_bytes(), raw)
        second = self.root / "again.evidence.json"
        write_stop_demo(second, "us")
        self.assertEqual(second.read_bytes(), raw)
        data = json.loads(raw)
        self.assertTrue(data["synthetic"])
        for key in ("filings", "sentiment", "actions"):
            self.assertEqual(data[key], [])
        self.assertFalse({"training", "probability", "labels", "outcomes"}.intersection(data))

    def test_local_units_clocks_and_sampled_fills_across_all_profiles(self):
        profiles = (("us", "XNAS", "USD", 1, 1), ("uk", "XLON", "GBP", .01, 1),
                    ("japan", "XTKS", "JPY", 1, 100), ("india", "NSE", "INR", 1, 1))
        for region, venue, currency, scale, lot in profiles:
            with self.subTest(region=region):
                path = self.root / f"{region}.evidence.json"
                info = write_stop_demo(path, region)
                view = load_evidence(path, date.fromisoformat(info["as_of"]))
                market = view.market(selector=info["selector"])
                self.assertEqual((market.exchange, view.currency, view.unit_scale, view.lot_size),
                                 (venue, currency, scale, lot))
                self.assertEqual(view.as_of, date(2025, 2, 12))
                self.assertEqual(len(view.issuers), 3)
                self.assertEqual(len(view.raw_bars), 4 * len(view.sessions))
                self.assertEqual(view.counts["unresolved"], 0)
                self.assertEqual(view.health()["invalid_calendar_sessions"], 0)
                self.assertEqual(view.health()["unreviewed_sessions"], 0)
                self.assertTrue(all(d.weekday() < 5 for d in view.sessions))
                self.assertTrue(all(len(series) == len(view.sessions) for series in market.series.values()))
                through = view.sessions.index(date.fromisoformat(info["base"]))
                self.assertEqual(len(view.sessions) - through - 1, 31)
                first = through + 1
                self.assertEqual(view.sessions[first].isoformat(), info["first_signal"])
                indexes = range(252, through - 4, 5)
                self.assertGreaterEqual(len(indexes), 120)
                self.assertGreaterEqual((view.sessions[indexes[-1]] - view.sessions[indexes[0]]).days, 1095)
                self.assertGreaterEqual(3 * len(indexes), 300)
                terms = _terms(market, None, 100000)
                for i in (*indexes[:4], indexes[-1], first):
                    day = view.sessions[i]
                    rows = market.candidates(i)
                    self.assertEqual([r["status"] for r in rows], ["WATCH"] * 3)
                    self.assertEqual(len({r["features"]["atr_14"] for r in rows}), 3)
                    distances = [stop_distance(r) for r in rows]
                    self.assertGreater(len({d["capped_input"] for d in distances}), 1)
                    self.assertTrue(any(d["sigma"] <= 4 for d in distances))
                    self.assertTrue(any(d["sigma"] > 4 for d in distances))
                    for row in rows:
                        plan = _size(market, row, day, terms, Decimal(10000))
                        result = _fill(market, plan, day, view.sessions[i + 1:i + 6], terms)
                        self.assertEqual(result.status, "completed")
                        self.assertGreaterEqual(result.quantity, lot)
                        self.assertEqual(result.quantity % lot, 0)
                        self.assertLessEqual(result.outlay, 10000)

    def test_three_label_states_and_snapshot_replay(self):
        path = self.root / "fixture.evidence.json"
        info = write_stop_demo(path, "us")
        market = load_evidence(path, date.fromisoformat(info["as_of"])).market(selector="full")
        terms = _terms(market, None, 100000)
        observed = set()
        for i in range(252, 302, 5):
            day = market.sessions[i]
            for row in market.candidates(i):
                plan = _size(market, row, day, terms, Decimal(10000))
                fill = _fill(market, plan, day, market.sessions[i + 1:i + 6], terms)
                observed.add((fill.sale_above_entry, fill.profit > 0))
        self.assertEqual(observed, {(False, False), (True, False), (True, True)})
        first = load_evidence(path, date.fromisoformat(info["first_signal"])).market(selector="full")
        snapshot = self.root / "practice.snapshot.json"
        saved = capture(first, snapshot, economic=True)
        self.assertEqual(saved["watch_count"], 3)
        self.assertEqual(evaluate(first, snapshot)["status"], "pending")
        self.assertEqual(evaluate(market, snapshot)["summary"]["completed"], 3)
