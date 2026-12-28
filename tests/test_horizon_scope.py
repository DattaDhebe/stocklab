"""A later calendar can show elapsed time without expanding a registered study."""

import json
import unittest

from stock_pick_lab.forecasts import prepare_forecasts
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_replay import replay_horizons
from stock_pick_lab.horizons import HorizonAudit, fictional_models
from tests import test_forecasts
from tests.test_funding import fixture, market_for


class HorizonScopeTests(unittest.TestCase):
    def study(self, last, cadence=5):
        case = test_forecasts.ForecastTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.market = market_for(fixture(count=last + 1))
        base = case.view(252)
        profiles = case.root / "models.json"
        profiles.write_text(json.dumps(fictional_models(base.as_of)), encoding="utf-8")
        case.book = case.root / "scope"
        study = prepare_forecasts(base, case.book, 2, case.model_id, base.as_of, .4,
                                  cadence=cadence, horizon_models=profiles)
        case.study_id = study["study_id"]
        return case

    def test_fifteenth_decision_counts_only_for_the_registered_signal(self):
        case = self.study(268)
        case.reserve(253)
        case.reserve(258)
        for index, elapsed in ((267, 0), (268, 1)):
            swing = case.review(index)["horizons"]["swing"]
            self.assertEqual(swing["reservations"], 2)
            self.assertEqual(swing["elapsed_windows"], elapsed)
            self.assertEqual(swing["registered_elapsed_windows"], elapsed)
            self.assertEqual(swing["registered_pending_windows"], 1 - elapsed)
            self.assertEqual(swing["outside_calendar"], 1)
            self.assertEqual(swing["outside_calendar_elapsed"], 0)
        case.market = market_for(fixture(count=349))
        audit = case.review(348)["horizons"]
        market = case.view(348)
        history = load_forecast_history(market, case.book, case.study_id)
        replay = replay_horizons(market, history)
        for name, allowed in (("swing", 1), ("positional", 0)):
            period = audit[name]
            self.assertEqual((period["elapsed_windows"], period["pending_windows"]), (2, 0))
            self.assertEqual(period["registered_elapsed_windows"], allowed)
            self.assertEqual(period["outside_calendar_elapsed"], 2 - allowed)
            self.assertEqual(period["outside_calendar"], replay[name]["outside_calendar"])
            years = replay[name]["walk_forward"]["annual_updates"]
            for group in ("all", "first_per_issuer"):
                self.assertEqual(sum(y[group]["offers"] for y in years.values()), allowed)
            self.assertEqual(period["registered_pending_windows"], replay[name]["pending"])
            self.assertEqual(period["registered_elapsed_windows"], replay[name]["mature"])
            self.assertEqual(period["graded_sales"], 0)
            self.assertIsNone(period["accuracy"])

    def test_missed_first_daily_signal_cannot_move_the_original_ninetieth_close(self):
        case = self.study(343, cadence=1)
        case.reserve(254)
        case.market = market_for(fixture(count=345))
        audit = case.review(344)["horizons"]
        self.assertEqual(audit["missing_dates"], [case.days[253].isoformat()])
        period = audit["positional"]
        self.assertEqual(period["elapsed_windows"], 1)
        self.assertEqual(period["outside_calendar"], 1)
        self.assertEqual(period["registered_elapsed_windows"], 0)
        self.assertEqual(period["registered_pending_windows"], 0)

    def test_legacy_elapsed_counts_alone_do_not_establish_original_registration(self):
        period = {"swing": 15, "positional": 90}
        audit = HorizonAudit({"profiles": {k: {"horizon_sessions": n} for k, n in period.items()}})
        rows = [{k: {"judgment": "kept"} for k in period}]
        audit.include(rows, 90)
        section = audit.report([], [])["positional"]
        self.assertEqual(section["elapsed_windows"], 1)
        self.assertIsNone(section["registered_elapsed_windows"])
        self.assertIsNone(section["outside_calendar"])
