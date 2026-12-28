"""The deadline and capacity of a fictional book are checked before writing."""

import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import pick_stocks
from tests import test_forecasts, test_history


class ForecastStatusTests(unittest.TestCase):
    def setUp(self):
        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case

    def status(self, i, *inputs):
        case = self.case
        args = ["forecast-status", "--evidence", str(case.evidence), "--selector", "full",
                "--book", str(case.book), "--study-id", case.study_id, "--as-of", str(case.days[i])]
        if inputs:
            args.extend(["--snapshot", str(inputs[0]), "--forecasts", str(inputs[1])])
        return run(parser().parse_args(args))

    def test_open_is_neither_missed_nor_complete_until_the_exact_buffer(self):
        case = self.case
        case.prepare("XTKS", "Asia/Tokyo", "JPY", cadence=1)
        signal = str(case.days[253])
        t = case.market.evidence._source.calendar[case.days[254]].opening - timedelta(seconds=30)
        with patch.object(forecasts, "_now", return_value=t - timedelta(microseconds=1)):
            live = case.review(253)
            self.assertEqual(live["missed_dates"], [])
            self.assertEqual(live["open_dates"], [signal])
            self.assertNotIn("missing_reservations", live["limitations"])
            for coverage in (live["reservation_coverage"], live["disjoint"]["coverage"]):
                self.assertEqual(coverage["open_sessions"], 1)
                self.assertEqual(coverage["open_rows"], 1)
                self.assertEqual(coverage["missed_sessions"], 0)
                self.assertEqual(coverage["missed_pending_rows"], 0)
                self.assertFalse(coverage["complete"])
            status = self.status(253)
            self.assertEqual(status["current"]["state"], "open")
            self.assertEqual(status["current"]["complete_before_utc"], t.isoformat())
            self.assertEqual(status["next_signal"]["date"], str(case.days[254]))
        with patch.object(forecasts, "_now", return_value=t):
            expired = case.review(253)
            self.assertEqual(expired["missed_dates"], [signal])
            self.assertEqual(expired["open_dates"], [])
            self.assertNotEqual(live["evidence_id"], expired["evidence_id"])
            self.assertEqual(self.status(253)["current"]["state"], "missed")

    def test_preflight_snapshot_window_and_no_writes(self):
        case = self.case
        case.prepare("XLON", "Europe/London", "GBP")
        baseline = {p: p.read_bytes() for p in case.book.iterdir()}
        inputs = case.inputs(253)
        t = case.market.at(253).cutoff + timedelta(seconds=300)
        with patch.object(forecasts, "_now", return_value=t):
            status = self.status(253, *inputs)
            check = status["preflight"]
            self.assertTrue(check["ready"])
            self.assertEqual(check["complete_by_utc"], t.isoformat())
            self.assertGreater(check["reservation_bytes"], inputs[0].stat().st_size // 2)
            with patch.object(forecasts, "_LIMIT", check["reservation_bytes"] - 1):
                self.assertFalse(self.status(253, *inputs)["preflight"]["ready"])
                with self.assertRaisesRegex(ValueError, "exceeds"):
                    forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *inputs)
        with patch.object(forecasts, "_now", return_value=t + timedelta(microseconds=1)):
            self.assertFalse(self.status(253, *inputs)["preflight"]["ready"])
        self.assertEqual(baseline, {p: p.read_bytes() for p in case.book.iterdir()})

    def test_exclusive_opening_buffer_wins_a_tie_with_snapshot_expiry(self):
        case = self.case
        index = 253
        market = case.view(index)
        deadline = market.evidence._source.calendar[case.days[index + 1]].opening - timedelta(seconds=30)
        before = deadline - timedelta(microseconds=1)
        capture = deadline - timedelta(seconds=300)
        snapshot, request = case.inputs(index)
        data = forecasts._record(market, market.as_of, capture.isoformat(), 3, 5, None, economic=True)
        snapshot.write_text(json.dumps(data))
        payload = json.loads(request.read_bytes())
        request.write_text(json.dumps(dict(payload, record_sha256=data["record_sha256"])))
        with patch.object(forecasts, "_now", return_value=before):
            self.assertTrue(self.status(index, snapshot, request)["preflight"]["ready"])
        with patch.object(forecasts, "_now", return_value=deadline):
            check = self.status(index, snapshot, request)["preflight"]
            self.assertFalse(check["ready"])
            self.assertEqual(check["blocked_by"], ["opening_buffer"])
        pending = case.book / f"{market.as_of}.receipt.pending"
        with (patch.object(forecasts, "_now", side_effect=lambda: deadline if pending.exists() else before),
              self.assertRaisesRegex(ValueError, "deadline")):
            forecasts.reserve_forecast(market, case.book, case.study_id, snapshot, request)
        self.assertTrue(list(case.book.glob("*.pending")))
        self.assertFalse(list(case.book.glob("*.receipt.json")))
        with self.assertRaises(ValueError):
            case.review()

    def test_recomputed_checksum_cannot_authorize_ambiguous_completion_times(self):
        case = self.case
        case.reserve(253)
        path, = case.book.glob("*.receipt.json")
        marker = json.loads(path.read_bytes())
        marker.pop("receipt_sha256")
        prefix = marker["completed_utc"].split("+")[0].split(".")[0]
        for suffix in (".000000001+00:00", ".0000000+00:00", "+00:60"):
            with self.subTest(suffix=suffix):
                replacement = dict(marker, completed_utc=prefix + suffix)
                replacement["receipt_sha256"] = forecasts._digest(replacement)
                path.write_text(json.dumps(replacement))
                with self.assertRaises(ValueError):
                    self.status(253)
                with self.assertRaises(ValueError):
                    case.reserve(253)
                with self.assertRaises(ValueError):
                    case.review()

    def test_an_open_slot_with_a_late_bar_is_still_a_data_gap(self):
        case = self.case
        case.data["bars"][506]["received_at"] = case.data["sessions"][254]["decision"]
        case.evidence.write_text(json.dumps(case.data))
        case.market = load_evidence(case.evidence, case.days[-1]).market(selector="full")
        start = case.market.at(253).cutoff
        end = case.market.evidence._source.calendar[case.days[254]].opening - timedelta(seconds=30)
        for clock, opened, missed in ((start, 1, 0), (end, 0, 1)):
            with patch.object(forecasts, "_now", return_value=clock):
                coverage = case.review(253)["decision_coverage"]
                self.assertEqual(coverage["dates_with_gaps"], 1)
                self.assertEqual(coverage["missed_dates_with_gaps"], missed)
                self.assertEqual(coverage["open_dates_with_gaps"], opened)
                self.assertEqual(coverage["dates_with_picks_and_gaps"], 0)

    def test_preflight_cannot_authorize_backfilling_or_a_reversed_clock(self):
        case = self.case
        case.reserve(258)
        inputs = case.inputs(253)
        start = case.market.at(253).cutoff
        with patch.object(forecasts, "_now", return_value=start):
            result = self.status(253, *inputs)
            self.assertFalse(result["preflight"]["ready"])
            self.assertIn("later_reservation", result["preflight"]["blocked_by"])
            with self.assertRaisesRegex(ValueError, "later recording"):
                forecasts.reserve_forecast(case.view(253), case.book, case.study_id, *inputs)
        end = case.market.evidence._source.calendar[case.days[254]].opening - timedelta(seconds=30)
        with patch.object(forecasts, "_now", side_effect=[start, end]):
            history = load_forecast_history(case.view(253), case.book, case.study_id)
            self.assertEqual(history.current_signal["state"], "missed")
        with patch.object(forecasts, "_now", side_effect=[end, start]), self.assertRaises(ValueError):
            load_forecast_history(case.view(253), case.book, case.study_id)

    def test_picks_keep_the_original_recording_state_and_do_not_invent_a_probability(self):
        case = self.case
        market = case.view(253)
        ticker = case.data["listings"][0]["ticker"]
        with patch.object(forecasts, "_now", return_value=market.evidence.cutoff):
            history = load_forecast_history(market, case.book, case.study_id)
        case.reserve(253)
        result = pick_stocks(market, history=history, ticker=ticker, basis="forecast")
        self.assertEqual(result["forecast_window_at_load"]["state"], "open")
        match, = result["matches"]
        self.assertIsNone(match["current"]["forecast"])
        self.assertEqual(match["current"]["direction"], "unavailable")
        self.assertEqual(match["track_record"]["coverage"]["open"], 1)
        self.assertEqual(match["track_record"]["coverage"]["missing"], 0)
        self.assertNotIn("missing_forecasts", match["track_record"]["review"]["reasons"])
        result["forecast_window_at_load"]["state"] = "changed"
        self.assertEqual(pick_stocks(market, history=history)["forecast_window_at_load"]["state"], "open")
        fresh = load_forecast_history(market, case.book, case.study_id)
        self.assertEqual(pick_stocks(market, history=fresh)["forecast_window_at_load"]["state"], "recorded")

    def test_pending_abstention_counts_once_and_refuses_whole_extra_batch(self):
        case = self.case
        case.prepare("NSE", "Asia/Kolkata", "INR", cadence=1)
        with patch.object(forecasts, "_ROW_LIMIT", 1):
            first = case.reserve(253, None)
            self.assertEqual(first["capacity"]["remaining_rows"], 0)
            self.assertTrue(case.reserve(253, None)["reused"])
            before = {p: p.read_bytes() for p in case.book.iterdir()}
            with self.assertRaisesRegex(ValueError, "capacity"):
                case.reserve(254, .6)
            self.assertEqual(before, {p: p.read_bytes() for p in case.book.iterdir()})
            status = self.status(253)
            self.assertEqual(status["current"]["state"], "recorded")
            self.assertEqual(status["pending_outcomes"], [
                {"date": str(case.days[253]), "matures_on": str(case.days[258])}])
            self.assertEqual(self.status(258)["pending_outcomes"], [])
            self.assertEqual(self.status(252)["capacity"]["used_rows"], 0)
            self.assertEqual(case.review(253)["capacity"], first["capacity"])

    def test_history_and_review_enforce_full_population_and_ignore_future_bodies(self):
        case = test_history.HistoryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.reserve(253, .9)
        case.reserve(258, .4)
        with patch.object(forecasts, "_ROW_LIMIT", 3):
            self.assertEqual(len(load_forecast_history(case.view(253), case.book, case.study)
                                 .at(case.view(253), 253)), 3)
            with self.assertRaises(ValueError):
                load_forecast_history(case.market, case.book, case.study)
            with self.assertRaisesRegex(ValueError, "capacity"):
                forecasts.review_forecasts(case.market, case.book, case.study)
            with self.assertRaisesRegex(ValueError, "capacity"):
                case.reserve(263, .7)
        # A smaller count in the receipt cannot silently change the grading population.
        receipt = case.book / f"{case.days[253]}.receipt.json"
        raw = json.loads(receipt.read_bytes())
        raw["candidate_rows"] = 1
        receipt.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            forecasts.review_forecasts(case.market, case.book, case.study)

    def test_actual_serialized_bytes_bound_new_reservations_and_both_readers(self):
        case = self.case
        case.reserve(253)
        size = sum(p.stat().st_size for p in case.book.glob("*.reservation.json"))
        with patch.object(forecasts, "_BYTE_LIMIT", size):
            self.assertEqual(self.status(253)["capacity"]["remaining_bytes"], 0)
            self.assertTrue(case.reserve(253)["reused"])
            with self.assertRaisesRegex(ValueError, "capacity"):
                case.reserve(258)
        with patch.object(forecasts, "_BYTE_LIMIT", size - 1):
            with self.assertRaises(ValueError):
                load_forecast_history(case.market, case.book, case.study_id)
            with self.assertRaisesRegex(ValueError, "capacity"):
                case.review()

    def test_malformed_receipt_cannot_free_capacity_or_claim_a_late_completion(self):
        case = self.case
        case.reserve(253)
        path, = case.book.glob("*.receipt.json")
        marker = json.loads(path.read_bytes())
        late = dict(marker, completed_utc=case.market.at(254).cutoff.isoformat())
        late.pop("receipt_sha256", None)
        late["receipt_sha256"] = forecasts._digest(late)
        for broken in (dict(marker, candidate_rows=0), late):
            path.write_text(json.dumps(broken))
            with self.assertRaises(ValueError):
                self.status(258)
            with self.assertRaises(ValueError):
                case.reserve(258)
            self.assertEqual(len(list(case.book.glob("*.reservation.json"))), 1)
