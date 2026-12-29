"""Issuer spacing is fixed by the planned sessions, before any sale is visible."""

import json
import unittest
from datetime import date, timedelta

from stock_pick_lab.horizon_replay import _FirstOffers
from stock_pick_lab.horizon_walk import WalkForward
from tests.test_horizon_walk import FORECAST, VIEW


def rows(*pairs):
    return [(i, {"issuer": issuer, "ticker": "XNAS:" + symbol}, None, None)
            for i, (issuer, symbol) in enumerate(pairs, 1)]


def reserve(audit, index, *pairs, end=200):
    day = date(2024, 12, 20) + timedelta(days=index * 2)
    return audit.reserve(index, day, rows(*pairs), end)


class FirstOffersTests(unittest.TestCase):
    def test_first_forecast_uses_the_full_walk_and_keeps_its_year_and_costs(self):
        walk = WalkForward()
        for i in range(120):
            day = date(2021, 1, 1) + timedelta(days=i)
            walk.begin(day)
            for _ in range(3):
                walk.record(walk.project(.55, .55, FORECAST), day + timedelta(days=15), VIEW)
        first = _FirstOffers(15)
        for i in range(2):
            day = date(2022, 1, 1) + timedelta(days=i)
            walk.begin(day)
            selected = first.reserve(i, day, rows(("A", "ALPHA")), 90)
            decision = walk.project(.55, .55, FORECAST)
            original = dict(VIEW, benchmark={"normal": None, "doubled": None})
            if not i:
                original["doubled"] = {"status": "unresolved"}
            walk.record(decision, day + timedelta(days=15), original)
            if selected:
                first.include({"original": original, "latest": original, "forecast": FORECAST}, decision)
        self.assertEqual(walk.report()["normal"]["completed"], 2)
        evidence = first.report()["original"]["doubled"]["outcome_evidence"]["included"]
        self.assertEqual(evidence["unresolved_stage_unknown"], 1)
        self.assertEqual(evidence["unresolved_before_entry"] + evidence["unresolved_after_entry"], 0)
        subset = first.report()["walk_forward"]
        self.assertEqual(subset["mature_forecasts"], {"adjusted": 1})
        self.assertEqual(subset["by_signal_year"]["2022"]["normal"], subset["normal"])
        self.assertEqual(subset["normal"]["score_minus_original"]["profit_brier_change"], -.27)
        change = subset["doubled"]["score_minus_original"]
        self.assertIsNone(change["profit_brier_change"])
        self.assertEqual(change["profit_brier_bounds"], [-.27, .33])
        walk.begin(date(2022, 2, 1))
        self.assertEqual(walk.fit.sales, 362)

    def test_session_boundaries_do_not_move_with_renames_repeats_or_the_year(self):
        short, long = _FirstOffers(15), _FirstOffers(90)
        for audit in (short, long):
            self.assertEqual(reserve(audit, 0, ("ALPHA", "OLD")), {1})
            self.assertEqual(reserve(audit, 15, ("ALPHA", "NEW"), ("BETA", "OLD")), {2})
        self.assertEqual(reserve(short, 16, ("ALPHA", "NEW")), {1})
        self.assertEqual(reserve(long, 16, ("ALPHA", "NEW")), set())
        self.assertEqual(reserve(long, 90, ("ALPHA", "NEW")), set())
        self.assertEqual(reserve(long, 91, ("ALPHA", "NEW")), {1})
        result = long.report()
        self.assertEqual((result["reservations"], result["overlapping"], result["issuers"]), (3, 3, 2))
        self.assertNotIn("ALPHA", json.dumps(result))

    def test_absent_release_is_local_to_that_issuer_and_horizon(self):
        audit = _FirstOffers(90)
        self.assertEqual(reserve(audit, 4, ("A", "OLD"), end=94), {1})
        self.assertEqual(reserve(audit, 95, ("A", "NEW"), ("B", "OLD"), end=94), {2})
        result = audit.report()
        self.assertEqual((result["overlapping"], result["unknown_release_overlaps"]), (1, 1))
        self.assertEqual((result["outside_calendar"], result["mature"], result["pending"]), (2, 0, 0))

    def test_invalid_group_never_partly_consumes_a_day(self):
        for invalid in (("A", "SECOND"), ("bad issuer", "SECOND"), (None, "SECOND"), ("B", "FIRST")):
            with self.subTest(invalid=invalid):
                audit = _FirstOffers(15)
                with self.assertRaises(ValueError):
                    reserve(audit, 1, ("A", "FIRST"), invalid)
                self.assertEqual(reserve(audit, 1, ("A", "FIRST")), {1})
                for index in (0, 1):
                    with self.assertRaises(ValueError):
                        reserve(audit, index, ("B", "NEW"))
                self.assertEqual(reserve(audit, 2, ("B", "NEW")), {1})
