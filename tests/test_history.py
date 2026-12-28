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

    def test_fifth_decision_grades_survive_revisions_without_changing_the_review_filter(self):
        self.reserve(253, .75)
        self.data["bars"].append(dict(self.data["bars"][516], close=120, low=119, revision=1,
                                      received_at=self.data["sessions"][259]["open"]))
        market = self.read(self.data).at(259).market(selector="full")
        history = load_forecast_history(market, self.book, self.study)
        last = history.last_mature(market, self.ticker)
        track = history.track_record(market, self.ticker)
        self.assertEqual(last["normal"]["result"], "loss")
        self.assertIn("negative_call_net", track["review"]["reasons"])
        self.assertEqual(last["due_date"]["cutoff"], market.at(258).cutoff.isoformat())
        for cost, expected in (("normal", "win"), ("doubled", "loss")):
            due = last["due_date"][cost]
            self.assertEqual((due["direction"], due["correct"], due["result"]), ("rise", True, expected))
            self.assertNotIn("execution", due)
            self.assertEqual(last[cost]["direction"], "fall")
            outcome = track["due_date"][cost]
            self.assertEqual(outcome["scored"]["correct"], 1)
            self.assertEqual(outcome["scored"]["changed"], 1)
            self.assertEqual(outcome["calls"]["changed"], 1)
            self.assertEqual(outcome["calls"]["wins"], int(expected == "win"))
            self.assertEqual(outcome["calls"]["net"], due["net_pnl"])
        self.assertFalse(pick_stocks(market, history=history, ticker=self.ticker,
                                     prior_result="win")["matches"])

    def test_first_receipt_after_maturity_leaves_original_prices_and_profit_unknown(self):
        self.reserve(253, .7)
        self.data["bars"][514]["received_at"] = self.data["sessions"][259]["open"]
        market = self.read(self.data).at(259).market(selector="full")
        history = load_forecast_history(market, self.book, self.study)
        last = history.last_mature(market, self.ticker)
        self.assertEqual(last["normal"]["result"], "win")
        due = last["due_date"]["normal"]
        self.assertEqual((due["direction"], due["result"]), ("unknown", "unresolved"))
        self.assertIsNone(due["correct"])
        self.assertIsNone(due["net_pnl"])
        for case in history.track_record(market, self.ticker)["due_date"].values():
            self.assertEqual(case["scored"]["unknown"], 1)
            self.assertEqual(case["calls"]["completed"], 0)
            self.assertEqual(case["calls"]["unresolved"], 1)
            self.assertIsNone(case["calls"]["net"])

    def test_custom_review_cutoff_cannot_move_the_scheduled_grading_clock(self):
        from stock_pick_lab.shortlist import _due_market

        decision = self.market.at(258).cutoff
        late = decision + timedelta(seconds=1)
        self.data["bars"].append(dict(self.data["bars"][516], close=120, low=119, revision=1,
                                      received_at=late.isoformat()))
        self.read(self.data)
        path = self.root / "evidence.json"
        view = load_evidence(path, self.days[258], late).market(selector="full")
        self.assertEqual(view.series[self.ticker][self.days[258]].close, 120)
        original = _due_market(view, 253)
        self.assertEqual(original.evidence.cutoff, decision)
        self.assertEqual(original.series[self.ticker][self.days[258]].close, 125.8)
        early = load_evidence(path, self.days[258], decision - timedelta(seconds=1)).market(selector="full")
        with self.assertRaises(ValueError):
            _due_market(early, 253)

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

    def test_last_mature_waits_for_the_fifth_close_and_never_skips_a_miss(self):
        self.reserve(253, .85)
        self.reserve(263, .7)
        for i, status, signal in ((257, "no_mature_window", None), (258, "scored", 253),
                                  (262, "scored", 253), (263, "missing", 258), (268, "scored", 263)):
            market = self.view(i)
            history = load_forecast_history(market, self.book, self.study)
            with self.subTest(index=i):
                last = history.last_mature(market, self.ticker)
                self.assertEqual(last["status"], status)
                self.assertEqual(last["signal_date"], self.days[signal].isoformat() if signal else None)
                self.assertEqual(last["end_date"], self.days[signal + 5].isoformat() if signal else None)
                if status != "scored":
                    for key in ("probability", "normal", "doubled"):
                        self.assertIsNone(last[key])
        with self.assertRaises(ValueError):
            history.last_mature(self.view(257), self.ticker)

    def test_last_mature_uses_overlapping_daily_record_and_no_files_after_startup(self):
        self.book = self.root / "daily-maturity"
        self.study = prepare_forecasts(self.view(252), self.book, 11, self.model,
                                       self.days[240], .48, cadence=1)["study_id"]
        for i, p in ((253, .1), (254, .5), (255, .8)):
            self.reserve(i, p)
        market = self.view(259)
        history = load_forecast_history(market, self.book, self.study)
        with (patch.object(Path, "open", side_effect=AssertionError("file read")),
              patch.object(market, "candidates", side_effect=AssertionError("screen replay"))):
            result = history.last_mature(market, self.ticker)
        self.assertEqual((result["signal_date"], result["end_date"]),
                         (self.days[254].isoformat(), self.days[259].isoformat()))
        self.assertEqual(result["probability"], .5)
        for case, state in (("normal", "win"), ("doubled", "loss")):
            self.assertEqual(result[case]["direction"], "rise")
            self.assertIs(result[case]["correct"], True)
            self.assertEqual(result[case]["result"], state)
        self.assertGreater(result["normal"]["net_pnl"], 0)
        self.assertLess(result["doubled"]["net_pnl"], 0)
        # The disjoint track starts on 253. Its only mature score was negative.
        track = history.track_record(market, self.ticker)
        self.assertEqual(track["economics"]["normal"]["calls"]["offered"], 0)

    def test_last_mature_distinguishes_exclusions_abstentions_and_issuer_changes(self):
        self.reserve(263, .6)
        late = {**self.data["listings"][0], "issuer": "OTHER", "from": self.days[266].isoformat(),
                "known_at": self.data["sessions"][266]["decision"]}
        self.data["listings"].extend([late, dict(late, ticker="XNAS:LATER", issuer="NEW")])
        market = self.read(self.data)
        history = load_forecast_history(market, self.book, self.study)
        for key, status in ((self.ticker, "identity_unknown"), ("XNAS:LATER", "absent"),
                            ("XNAS:B", "abstained"), ("XNAS:C", "excluded")):
            with self.subTest(ticker=key):
                last = history.last_mature(market, key)
                self.assertEqual(last["status"], status)
                self.assertEqual(last["signal_date"], self.days[263].isoformat())
                for field in ("probability", "normal", "doubled"):
                    self.assertIsNone(last[field])

    def test_last_mature_non_call_can_be_correct_on_a_flat_or_lower_close(self):
        self.reserve(263, 0)
        first = load_forecast_history(self.market, self.book, self.study)
        missed_rise = first.last_mature(self.market, self.ticker)["normal"]
        self.assertIs(missed_rise["correct"], False)
        self.assertEqual(missed_rise["result"], "non_call")
        self.assertIsNone(missed_rise["net_pnl"])
        self.data["bars"][2 * 268].update(close=126.4632, low=126.4)
        market = self.read(self.data)
        last = load_forecast_history(market, self.book, self.study).last_mature(market, self.ticker)
        self.assertEqual((last["status"], last["probability"]), ("scored", 0))
        for case, direction in (("normal", "flat"), ("doubled", "fall")):
            self.assertEqual(last[case]["direction"], direction)
            self.assertIs(last[case]["correct"], True)
            self.assertEqual(last[case]["result"], "non_call")
            self.assertIsNone(last[case]["net_pnl"])

    def test_last_mature_exact_break_even_is_distinct_from_a_correct_rise(self):
        self.data["cost_bps"] = 0
        # At five basis points per side these prices give exactly equal cash amounts.
        self.data["bars"][2 * 264].update(open=125.937, low=125.9)
        self.data["bars"][2 * 268].update(close=126.063, low=125.95)
        self.market = self.read(self.data)
        self.book = self.root / "breakeven"
        self.study = prepare_forecasts(self.view(252), self.book, 3, self.model,
                                       self.days[240], .48)["study_id"]
        self.reserve(263, .65)
        history = load_forecast_history(self.market, self.book, self.study)
        last = history.last_mature(self.market, self.ticker)
        self.assertIs(last["normal"]["correct"], True)
        self.assertEqual(last["normal"]["result"], "breakeven")
        self.assertEqual(last["normal"]["net_pnl"], 0)
        self.assertEqual(last["doubled"]["result"], "loss")

    def test_last_mature_unknown_path_and_stopped_trade_are_separate(self):
        self.reserve(263, .85)
        del self.data["bars"][2 * 268]
        for stopped in (False, True):
            if stopped:
                self.data["bars"][2 * 264]["low"] = 110
            market = self.read(self.data)
            history = load_forecast_history(market, self.book, self.study)
            last = history.last_mature(market, self.ticker)
            for case in ("normal", "doubled"):
                self.assertEqual(last[case]["direction"], "unknown")
                self.assertIsNone(last[case]["correct"])
                self.assertEqual(last[case]["result"], "loss" if stopped else "unresolved")
                if stopped:
                    self.assertLess(last[case]["net_pnl"], 0)
                else:
                    self.assertIsNone(last[case]["net_pnl"])

    def test_last_mature_verifiable_opening_miss_is_not_a_loss(self):
        self.reserve(263, .6)
        self.data["bars"][2 * 264].update(open=130, high=131)
        market = self.read(self.data)
        last = load_forecast_history(market, self.book, self.study).last_mature(market, self.ticker)
        for case in ("normal", "doubled"):
            self.assertEqual((last[case]["direction"], last[case]["result"]), ("unfilled", "unfilled"))
            self.assertIsNone(last[case]["correct"])
            self.assertIsNone(last[case]["net_pnl"])

    def test_last_mature_reconciles_to_agent_history_at_registered_capital(self):
        self.book = self.root / "registered"
        self.study = prepare_forecasts(self.view(252), self.book, 1, self.model,
                                       self.days[240], .48, capital=5000.)["study_id"]
        self.reserve(253, .8, capital=5000.)
        history = load_forecast_history(self.market, self.book, self.study)
        last = history.last_mature(self.market, self.ticker)
        record, = pick_stocks(self.market, ticker=self.ticker, history=history,
                              capital=250000, cost_bps=100)["matches"]
        for case in ("normal", "doubled"):
            ledger = record["track_record"]["economics"][case]["calls"]
            self.assertEqual(last[case]["net_pnl"], ledger["completed_net"])
        self.assertEqual(last["end_date"], self.days[258].isoformat())
