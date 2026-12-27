"""Preserve original calls, calendar visibility and valuation terms across replay."""

import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizons import fictional_models
from stock_pick_lab.picks import pick_stocks
from tests import test_forecasts
from tests.test_evidence import fixture
from tests.test_forecast_calendar import market


class ForecastIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_direct_review_rebuilds_mutable_prices_and_cost_terms(self):
        case = self.case
        case.reserve(253)
        view = case.view(258)
        history = load_forecast_history(view, case.book, case.study_id)
        ticker = case.data["listings"][0]["ticker"]
        expected = history.track_record(view, ticker)
        prior = history.last_mature(view, ticker)
        self.assertGreater(prior["normal"]["net_pnl"], 0)
        scenario = history.track_record(view, ticker, cost_bps=1000)
        self.assertFalse(scenario["uses_study_terms"])
        self.assertLess(scenario["economics"]["normal"]["calls"]["net"], 0)
        view.cost_bps = 1000
        view.sell_tax_bps = 1000
        self.assertEqual(history.track_record(view, ticker)["cost_bps"], case.data["cost_bps"])
        self.assertEqual(history.last_mature(view, ticker), prior)
        view.series[ticker].pop(case.days[258])
        view.evidence.issuers.clear()
        self.assertEqual(history.track_record(view, ticker), expected)
        self.assertEqual(history.last_mature(view, ticker), prior)
        self.assertEqual(history.track_record(view, ticker, cost_bps=1000), scenario)
        with patch.object(view, "reproject", wraps=view.reproject) as project:
            row, = pick_stocks(view, history=history, ticker=ticker)["matches"]
            self.assertEqual(row["last_mature"], prior)
            self.assertEqual(row["track_record"], expected)
            # One projection for the ranked screen and one for its final
            # consistency check, including any changes during grading.
            self.assertEqual(project.call_count, 2)
        # A changed underlying manifest must fail even after the old ID was cached.
        view.evidence._source.profile["cost_bps"] = 900
        for check in (history.track_record, history.last_mature):
            with self.assertRaises(ValueError):
                check(view, ticker)

    def test_verified_completion_time_and_call_list_are_immutable(self):
        case = self.case
        first = case.reserve(253, .5)
        later = case.reserve(258, .49)
        hour = case.view(253)
        partial = load_forecast_history(hour, case.book, case.study_id)
        ticker = case.data["listings"][0]["ticker"]
        self.assertEqual(dict(partial._receipts), {253: (first["recorded_utc"], (ticker,))})
        full = load_forecast_history(case.market, case.book, case.study_id)
        self.assertEqual(full._receipts[258], (later["recorded_utc"], ()))
        self.assertEqual(full._receipts[253], partial._receipts[253])
        with self.assertRaises(TypeError):
            full._receipts[253] = full._receipts[258]
        with self.assertRaises(TypeError):
            full._receipts[253][1][0] = "XNAS:OTHER"

    def test_review_uses_post_inspection_clock_for_last_open_slot(self):
        case = self.case
        case.reserve(253)
        deadline = case.market.evidence._source.calendar[case.days[259]].opening - timedelta(seconds=30)
        early = deadline - timedelta(microseconds=1)
        with patch.object(forecasts, "_now", return_value=deadline):
            expired = case.review(258)
        with patch.object(forecasts, "_now", side_effect=[early, deadline]):
            reviewed = case.review(258)
        self.assertEqual(reviewed["open_dates"], [])
        self.assertEqual(reviewed["missed_dates"], [str(case.days[258])])
        self.assertEqual(reviewed, expired)
        with (patch.object(forecasts, "_now", side_effect=[deadline, early]),
              self.assertRaisesRegex(ValueError, "clock")):
            case.review(258)
        with (patch.object(forecasts, "_now", side_effect=[early, early, deadline]),
              self.assertRaisesRegex(ValueError, "deadline")):
            case.review(258)

    def horizon_book(self, count):
        case = self.case
        case.data = fixture(count=count)
        case.market = market(case.data, count - 1)
        models = case.root / "profiles.json"
        models.write_text(json.dumps(fictional_models(case.days[252])), encoding="utf-8")
        case.book = case.root / "long"
        plan = forecasts.prepare_forecasts(case.view(252), case.book, 1, case.model_id,
                                           case.days[249], .46, horizon_models=models)
        case.study_id = plan["study_id"]
        case.reserve(253)
        return case

    def test_long_windows_bind_reviews_available_by_signal_until_original_terminal(self):
        case = self.horizon_book(345)
        sessions = case.data["sessions"]
        for i in (259, 268, 343):
            with self.subTest(session=i):
                original = sessions[i].copy()
                sessions[i].update(calendar_known_at=sessions[254]["close"],
                                    calendar_received_at=sessions[254]["open"],
                                    calendar_expires_at=sessions[i]["decision"])
                load_forecast_history(market(case.data, 344), case.book, case.study_id)
                sessions[i].update(calendar_known_at=sessions[253]["close"],
                                    calendar_received_at=sessions[253]["open"])
                changed = market(case.data, 344)
                with self.assertRaises(ValueError):
                    load_forecast_history(changed, case.book, case.study_id)
                with self.assertRaises(ValueError):
                    forecasts.review_forecasts(changed, case.book, case.study_id)
                with self.assertRaises(ValueError):
                    forecasts.reserve_forecast(market(case.data), case.book, case.study_id, *case.inputs(253))
                sessions[i] = original
        sessions[344].update(calendar_known_at=sessions[253]["decision"],
                             calendar_expires_at=sessions[344]["decision"])
        load_forecast_history(market(case.data, 344), case.book, case.study_id)

    def test_appended_calendar_does_not_extend_or_invalidate_short_registration(self):
        case = self.horizon_book(261)
        data = fixture(count=345)
        sessions = data["sessions"]
        sessions[261].update(calendar_known_at=sessions[253]["decision"],
                             calendar_expires_at=sessions[261]["decision"])
        history = load_forecast_history(market(data, 344), case.book, case.study_id)
        self.assertEqual(history.horizon_calendar_sessions, 8)
        sessions[260].update(calendar_known_at=sessions[253]["decision"],
                             calendar_expires_at=sessions[260]["decision"])
        with self.assertRaises(ValueError):
            load_forecast_history(market(data, 344), case.book, case.study_id)

    def test_ordinary_direction_window_keeps_exactly_five_future_sessions(self):
        case = self.case
        case.reserve(253)
        sessions = case.data["sessions"]
        sessions[259].update(calendar_known_at=sessions[253]["decision"],
                             calendar_expires_at=sessions[259]["decision"])
        load_forecast_history(market(case.data, 263), case.book, case.study_id)
