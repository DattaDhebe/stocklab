"""Startup-only access to synthetic, preregistered probability records."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import _checked, prepare_forecasts, reserve_forecast
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.snapshot import _record
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = self.root / "reservations"
        self.data = fixture(count=269)
        self.days = [date.fromisoformat(d["date"]) for d in self.data["sessions"]]
        source = self.data["listings"][0]
        self.ticker = source["ticker"]
        bars = [b for b in self.data["bars"] if b["ticker"] == self.ticker]
        for name, eligible in (("B", True), ("C", False)):
            key = "XNAS:" + name
            self.data["listings"].append(dict(source, ticker=key, issuer=name, eligible=eligible))
            self.data["bars"].extend(dict(b, ticker=key, issuer=name) for b in bars)
        self.market = self.read(self.data)
        self.model = "3e" * 32
        plan = prepare_forecasts(self.view(252), self.book, 3, self.model, self.days[240], .48)
        self.study = plan["study_id"]

    def read(self, data):
        path = self.root / "evidence.json"
        path.write_text(json.dumps(data), encoding="utf8")
        return load_evidence(path, self.days[-1]).market(selector="full")

    def view(self, i):
        return self.market.at(i).market(selector="full")

    def reserve(self, index, p, *, capital=100000.0):
        view = self.view(index)
        clock = view.evidence.cutoff
        original = _record(view, self.days[index], clock.isoformat(), 3, 5, None, economic=True, capital=capital)
        request = {"format": 1, "model_id": self.model, "date": original["cutoff"],
                   "record_sha256": original["record_sha256"],
                   "forecasts": [{"ticker": row["ticker"], "issuer": row["issuer"],
                                  "probability": p if row["ticker"] == self.ticker else None}
                                 for row in original["candidates"]]}
        snapshot = self.root / f"snapshot-{index}.json"
        inputs = self.root / f"input-{index}.json"
        snapshot.write_text(json.dumps(original), encoding="utf8")
        inputs.write_text(json.dumps(request), encoding="utf8")
        with patch("stock_pick_lab.forecasts._now", return_value=clock + timedelta(seconds=3)):
            return reserve_forecast(view, self.book, self.study, snapshot, inputs)["reservation_id"]

    def test_exact_session_results_and_previous_schedule_including_misses(self):
        first, last = self.reserve(253, 0), self.reserve(263, .8)
        before = {p: p.read_bytes() for p in self.book.iterdir()}
        with patch("stock_pick_lab.economics._fill", side_effect=AssertionError("Unexpected evaluation")):
            history = load_forecast_history(self.market, self.book, self.study)
        self.assertEqual(before, {p: p.read_bytes() for p in self.book.iterdir()})
        self.assertEqual((history.study_id, history.model_id), (self.study, self.model))
        for i, expected in ((0, None), (253, None), (254, 253), (258, 253), (263, 258), (268, 263)):
            self.assertEqual(history.previous_index(self.market, i), expected)
        for i in (252, 254, 258, 268):
            self.assertEqual(history.at(self.market, i), {})
        rows = history.at(self.market, 253)
        self.assertEqual(set(rows), {self.ticker, "XNAS:B", "XNAS:C"})
        self.assertEqual(rows[self.ticker], {"probability": 0., "status": "scored", "issuer": "CITY",
                                            "model_id": self.model, "reservation_id": first})
        for name, state in (("B", "abstained"), ("C", "excluded")):
            self.assertEqual(rows["XNAS:" + name], {"probability": None, "status": state,
                                                   "issuer": name, "reservation_id": first,
                                                   "model_id": self.model})
        self.assertEqual(history.at(self.market, 263)[self.ticker]["reservation_id"], last)
        self.assertNotIn(str(self.book), repr(history))

    def test_startup_snapshot_does_not_reread_files_or_recompute_screens(self):
        self.reserve(253, .65)
        history = load_forecast_history(self.market, self.book, self.study)
        returned = history.at(self.market, 253)
        returned[self.ticker]["probability"] = 1
        returned.clear()
        self.reserve(258, .25)
        with (patch.object(Path, "open", side_effect=AssertionError("file read")),
              patch.object(Path, "iterdir", side_effect=AssertionError("filesystem scan")),
              patch.object(self.market, "candidates", side_effect=AssertionError("recomputed screen"))):
            self.assertEqual(history.at(self.market, 253)[self.ticker]["probability"], .65)
            self.assertEqual(history.at(self.market, 258), {})
            self.assertEqual(history.previous_index(self.market, 263), 258)
        refreshed = load_forecast_history(self.market, self.book, self.study)
        self.assertEqual(refreshed.at(self.market, 258)[self.ticker]["probability"], .25)

    def test_historical_startup_never_exposes_or_reads_future_forecasts(self):
        self.reserve(253, .7)
        self.reserve(263, .1)
        later = self.book / f"{self.days[263]}.reservation.json"
        later.write_text("{}", encoding="utf8")
        market = self.view(253)
        history = load_forecast_history(market, self.book, self.study)
        self.assertEqual(history.at(market, 253)[self.ticker]["probability"], .7)
        self.assertIsNone(history.previous_index(market, 253))
        for i in (True, 1., -1, 254, 263):
            for query in (history.at, history.previous_index):
                with self.subTest(index=i), self.assertRaises(ValueError):
                    query(market, i)
        with self.assertRaises(ValueError):
            load_forecast_history(self.market, self.book, self.study)

    def test_future_completion_and_mid_read_replacement_block_startup(self):
        self.reserve(253, .86)
        market = self.view(253)
        with (patch("stock_pick_lab.forecasts._now", return_value=market.evidence.cutoff),
              self.assertRaises(ValueError)):
            load_forecast_history(market, self.book, self.study)

        def changed(*args):
            saved = _checked(*args)
            path = self.book / f"{self.days[253]}.reservation.json"
            path.write_bytes(path.read_bytes() + b" ")
            return saved

        with (patch("stock_pick_lab.forecasts._checked", side_effect=changed),
              self.assertRaises(ValueError) as failed):
            load_forecast_history(market, self.book, self.study)
        self.assertNotIn(str(self.book), str(failed.exception))

    def test_market_identity_calendar_and_model_pins(self):
        self.reserve(253, .6)
        history = load_forecast_history(self.market, self.book, self.study)
        self.assertEqual(history.at(self.market.reproject(), 253), history.at(self.market, 253))
        self.data["bars"][0]["volume"] += 1
        for bad in (self.read(self.data), self.market.evidence.market(),
                    self.market.evidence.market(3, selector="full"),
                    self.read(fixture("XLON", "Europe/London", "GBP", count=269))):
            for query in (history.at, history.previous_index):
                with self.assertRaises(ValueError):
                    query(bad, 253)
            with self.assertRaises(ValueError):
                load_forecast_history(bad, self.book, self.study)
        with self.assertRaises(ValueError):
            history.at(self.view(258), 253)
        with self.assertRaises(ValueError):
            load_forecast_history(self.market, self.book, "ff" * 32)

    def test_missing_receipt_unknown_file_and_changed_population_block_the_book(self):
        self.reserve(253, .6)
        marker = self.book / f"{self.days[253]}.receipt.json"
        raw = marker.read_bytes()
        marker.unlink()
        with self.assertRaises(ValueError):
            load_forecast_history(self.market, self.book, self.study)
        marker.write_bytes(raw)
        extra = self.book / "unrecognized"
        extra.touch()
        with self.assertRaises(ValueError):
            load_forecast_history(self.market, self.book, self.study)
        extra.unlink()
        record = self.book / f"{self.days[253]}.reservation.json"
        data = json.loads(record.read_bytes())
        data["snapshot"]["candidates"][0]["issuer"] = "OTHER"
        record.write_text(json.dumps(data), encoding="utf8")
        receipt = json.loads(raw)
        receipt["forecast_sha256"] = _digest(data)
        marker.write_text(json.dumps(receipt), encoding="utf8")
        with self.assertRaises(ValueError):
            load_forecast_history(self.market, self.book, self.study)

    def test_track_record_uses_frozen_terms_and_keeps_missing_slot_out_of_net(self):
        self.data["bars"][2 * 254]["low"] = 110
        self.market = self.read(self.data)
        self.reserve(253, .75)
        self.reserve(263, .3)
        history = load_forecast_history(self.market, self.book, self.study)
        with (patch.object(Path, "open", side_effect=AssertionError("file read")),
              patch.object(self.market, "candidates", side_effect=AssertionError("screen replay"))):
            result = history.track_record(self.market, self.ticker)
            abstained = history.track_record(self.market, "XNAS:B")
            excluded = history.track_record(self.market, "XNAS:C")
        counts = result["coverage"]
        self.assertEqual((counts["windows"], counts["mature"], counts["pending"]), (3, 3, 0))
        self.assertEqual((counts["missing_mature"], counts["scored"], counts["positive_calls"]), (1, 2, 1))
        self.assertEqual(abstained["coverage"]["abstained"], 2)
        self.assertEqual(excluded["coverage"]["excluded"], 2)
        for case in ("normal", "doubled"):
            observed = result["direction"][case]["scored"]
            self.assertEqual((observed["known"], observed["correct"], observed["rises"]), (2, 1, 2))
            self.assertEqual(observed["non_rise"]["accuracy"], 0)
            calls = result["economics"][case]["calls"]
            self.assertEqual((calls["completed"], calls["losses"], calls["wins"]), (1, 1, 0))
            self.assertLess(calls["completed_net"], 0)
            self.assertIsNone(calls["net"])
            self.assertIsNone(calls["mean_net_per_session"])
        self.assertIn("missing_forecasts", result["review"]["reasons"])
        self.assertIn("negative_call_net", result["review"]["reasons"])
        self.assertFalse(result["review"]["approved"])
        self.assertFalse(result["verified_accuracy"])
        self.assertFalse(result["automatic_promotion"])
        json.dumps(result, allow_nan=False)

    def test_track_record_daily_missed_window_reserves_all_five_sessions(self):
        self.book = self.root / "daily"
        self.study = prepare_forecasts(self.view(252), self.book, 11, self.model,
                                       self.days[240], .48, cadence=1)["study_id"]
        for index, probability in ((254, .9), (258, .3), (263, .8)):
            self.reserve(index, probability)
        market = self.view(263)
        history = load_forecast_history(market, self.book, self.study)
        result = history.track_record(market, self.ticker)
        counts = result["coverage"]
        self.assertEqual((counts["scheduled"], counts["windows"], counts["missing"]), (11, 3, 1))
        self.assertEqual((counts["mature"], counts["pending"], counts["scored"]), (2, 1, 2))
        self.assertEqual(result["direction"]["normal"]["scored"]["known"], 1)
        self.assertEqual(result["economics"]["normal"]["calls"]["offered"], 0)
        self.assertIn("no_direction_lift", result["review"]["reasons"])

    def test_track_record_unknown_outcome_and_conflicting_current_identity(self):
        self.reserve(253, .55)
        del self.data["bars"][2 * 258]
        market = self.read(self.data)
        history = load_forecast_history(market, self.book, self.study)
        result = history.track_record(market, self.ticker)
        self.assertEqual(result["direction"]["normal"]["scored"]["unknown"], 1)
        self.assertEqual(result["economics"]["normal"]["calls"]["unresolved"], 1)
        self.assertIsNone(result["economics"]["normal"]["calls"]["completed_net"])
        self.data["listings"].append({**self.data["listings"][0], "issuer": "OTHER",
                                      "from": self.days[266].isoformat(),
                                      "known_at": self.data["sessions"][266]["decision"]})
        market = self.read(self.data)
        history = load_forecast_history(market, self.book, self.study)
        result = history.track_record(market, self.ticker)
        self.assertIn("identity_unavailable", result["review"]["reasons"])
        self.assertEqual(result["direction"]["normal"]["scored"]["known"], 0)
        self.assertIsNone(result["economics"]["normal"]["calls"]["net"])
        for invalid in ("XLON:007.A", "007.A", [], None):
            with self.assertRaises(ValueError):
                history.track_record(market, invalid)

    def test_track_record_priced_cases_and_exact_prior_at_current_cutoff(self):
        for i in (253, 258, 263):
            self.reserve(i, .55)
        history = load_forecast_history(self.market, self.book, self.study)
        result = history.track_record(self.market, self.ticker, capital=200000, cost_bps=5)
        self.assertFalse(result["uses_study_terms"])
        normal = result["economics"]["normal"]["calls"]
        self.assertEqual(normal["completed"], 3)
        self.assertEqual(normal["net"], normal["completed_net"])
        self.assertLess(result["economics"]["doubled"]["calls"]["net"], normal["net"])
        self.assertEqual(result["direction"]["normal"]["scored"]["prior"]["probability"], .48)
        self.assertAlmostEqual(normal["mean_net_per_session"], normal["net"] / 3)
        self.assertEqual(normal["idle"], 0)
        for invalid in (True, -1, "10"):
            with self.assertRaises(ValueError):
                history.track_record(self.market, self.ticker, cost_bps=invalid)

    def test_agent_overrides_never_change_the_registered_forecast_history(self):
        self.book = self.root / "small"
        self.study = prepare_forecasts(self.view(252), self.book, 1, self.model,
                                       self.days[240], .48, capital=5000.)["study_id"]
        self.reserve(253, .75, capital=5000.)
        history = load_forecast_history(self.market, self.book, self.study)
        args = {"ticker": self.ticker, "history": history}
        default, = pick_stocks(self.market, **args)["matches"]
        changed, = pick_stocks(self.market, **args, capital=250000., cost_bps=100.)["matches"]
        known = default["track_record"]
        self.assertEqual(known, changed["track_record"])
        self.assertTrue(known["uses_study_terms"])
        self.assertEqual(known["reference_per_offer"], 500)
        self.assertNotEqual(default["current"]["levels"], changed["current"]["levels"])
