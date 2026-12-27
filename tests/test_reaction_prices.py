"""Fictional announcement responses at independent historical decision clocks."""

import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.reaction_prices import reaction_prices
from tests.test_evidence import fixture


def prices(*profile):
    data = fixture(*profile, count=32)
    for i in range(32):
        stock, index = data["bars"][2 * i:2 * i + 2]
        price = 102 if i % 2 else 100
        stock.update(open=price, high=price + 1, low=price - 1, close=price, volume=10 * i)
        index.update(open=100, high=101, low=99, close=100)
    for offset, close, benchmark in ((0, 105, 101), (2, 99, 98), (4, 112, 104)):
        i = 25 + offset
        data["bars"][2 * i].update(open=103, low=95, high=115, close=close, volume=230)
        data["bars"][2 * i + 1].update(low=90, high=110, close=benchmark)
    return data


def market(data, end=-1, cutoff=None):
    day = date.fromisoformat(data["sessions"][end]["date"])
    return Evidence(_Manifest(data), day, cutoff).market()


def observe(data, *, start=25, published=22, end=-1, cutoff=None, issuer="CITY"):
    view = market(data, end, cutoff)
    return reaction_prices(view, data["listings"][0]["ticker"], issuer, start, view.sessions[published])


class ReactionPriceTests(unittest.TestCase):
    def test_raw_response_and_prepublication_medians_are_unitless_across_venues(self):
        for profile in ((), ("XLON", "Europe/London", "GBP", .01), ("NSE", "Asia/Kolkata", "INR", 1)):
            data = prices(*profile)
            result = observe(data)
            self.assertEqual(result["opening_gap_pct"], 3.)
            self.assertAlmostEqual(result["open_to_close_pct"], 200 / 103)
            self.assertEqual(result["baseline_pairs"], 20)
            self.assertAlmostEqual(result["usual_abs_excess_pp"], (2 + 200 / 102) / 2)
            # Changes end on sessions 2..21. The next three sessions are already post-publication.
            self.assertEqual(result["relative_volume"], 230 / 115)
            for horizon, stock, benchmark in ((1, 5., 1.), (3, -1., -2.), (5, 12., 4.)):
                with self.subTest(profile=profile, horizon=horizon):
                    result_day = result["horizons"][str(horizon)]
                    self.assertEqual(result_day, {
                        "status": "priced", "reason": None, "end": data["sessions"][24 + horizon]["date"],
                        "stock_return_pct": stock, "benchmark_return_pct": benchmark, "excess_pp": stock - benchmark,
                    })
            json.dumps(result, allow_nan=False)

    def test_maturity_and_missing_prior_close_do_not_fabricate_a_return(self):
        data = prices()
        cutoff = datetime.fromisoformat(data["sessions"][27]["decision"]) - timedelta(microseconds=1)
        h = observe(data, end=27, cutoff=cutoff)["horizons"]
        self.assertEqual(h["1"]["status"], "priced")
        self.assertEqual(h["3"]["status"], "pending")
        self.assertEqual(h["5"]["status"], "pending")
        self.assertIsNone(h["5"]["end"])
        self.assertIsNone(h["3"]["stock_return_pct"])
        result = observe(data, start=0, published=0)
        self.assertEqual(result["baseline_pairs"], 0)
        self.assertIsNone(result["opening_gap_pct"])
        self.assertTrue(all(row["status"] == "unavailable" for row in result["horizons"].values()))

    def test_independent_terminal_vintages_keep_post_decision_corrections_out(self):
        data = prices()
        sessions = data["sessions"]
        late = datetime.fromisoformat(sessions[29]["decision"]) + timedelta(microseconds=1)
        data["bars"].extend([
            dict(data["bars"][48], revision=1, close=200, high=201, received_at=sessions[26]["open"]),
            dict(data["bars"][50], revision=1, volume=920, received_at=sessions[26]["open"]),
            dict(data["bars"][58], revision=1, close=80, low=79, received_at=late.isoformat()),
        ])
        early = observe(data, end=29, cutoff=late)
        self.assertEqual(early, observe(data))
        self.assertEqual((early["opening_gap_pct"], early["relative_volume"]), (3., 2.))
        self.assertEqual([h["stock_return_pct"] for h in early["horizons"].values()], [5., -50.5, -44.])
        data["bars"][51]["received_at"] = sessions[26]["open"]
        result = observe(data)["horizons"]
        self.assertIsNone(result["1"]["benchmark_return_pct"])
        self.assertEqual(result["3"]["benchmark_return_pct"], -2.)

    def test_full_stock_path_never_skips_a_missing_or_misidentified_intervening_quote(self):
        for defect in ("missing", "issuer", "withdrawn", "calendar", "inventory", "membership", "split", "dividend"):
            data = prices()
            sessions = data["sessions"]
            if defect == "missing":
                del data["bars"][52]
            elif defect == "issuer":
                data["bars"][52]["issuer"] = "OTHER"
            elif defect == "withdrawn":
                data["bars"][52]["withdrawn"] = True
            elif defect == "calendar":
                sessions[26].update(calendar_known_at=sessions[26]["open"], calendar_expires_at=sessions[26]["close"])
            elif defect == "inventory":
                del sessions[26]["actions_reviewed_at"]
            elif defect == "membership":
                data["listings"][0]["through"] = sessions[25]["date"]
            else:
                terms = {"amount": .5} if defect == "dividend" else {"numerator": 2, "denominator": 1}
                data["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": defect,
                                    "ex_date": sessions[26]["date"], "known_at": sessions[24]["close"], **terms}]
            with self.subTest(defect=defect):
                h = observe(data)["horizons"]
                self.assertEqual(h["1"]["stock_return_pct"], 5.)
                for length in ("3", "5"):
                    self.assertEqual(h[length]["status"], "unavailable")
                    self.assertIsNotNone(h[length]["reason"])
                    self.assertIsNone(h[length]["stock_return_pct"])
                    self.assertIsNone(h[length]["excess_pp"])

    def test_previous_day_review_and_issuer_are_required_even_with_all_response_bars(self):
        for defect in ("wrong", "inventory", "calendar"):
            data = prices()
            if defect == "inventory":
                del data["sessions"][24]["actions_reviewed_at"]
            if defect == "calendar":
                s = data["sessions"][24]
                s.update(calendar_known_at=s["open"], calendar_expires_at=s["decision"])
            result = observe(data, issuer="OTHER" if defect == "wrong" else "CITY")
            self.assertIsNone(result["opening_gap_pct"])
            self.assertIsNone(result["open_to_close_pct"])
            self.assertIsNone(result["relative_volume"])
            self.assertTrue(all(v["status"] == "unavailable" for v in result["horizons"].values()))

    def test_unavailable_benchmark_keeps_the_raw_stock_response(self):
        data = prices()
        del data["bars"][53]
        h = observe(data)["horizons"]
        self.assertEqual(h["1"]["excess_pp"], 4.)
        for key in ("3", "5"):
            self.assertIsNone(h[key]["excess_pp"])
            self.assertIsNone(h[key]["benchmark_return_pct"])
            self.assertEqual(h[key]["status"], "priced")
        del data["benchmark"]
        data["bars"] = [b for b in data["bars"] if not b["ticker"].startswith("INDEX:")]
        result = observe(data)
        self.assertEqual(result["horizons"]["5"]["stock_return_pct"], 12.)
        self.assertEqual(result["baseline_pairs"], 0)
        self.assertIsNone(result["usual_abs_excess_pp"])
        self.assertIsNone(result["relative_volume"])

    def test_prepublication_baseline_never_bridges_gaps_or_uses_later_repairs(self):
        data = prices()
        # Two interior gaps cost two changes each, the last costs one.
        for row in (data["bars"][10], data["bars"][27], data["bars"][42]):
            row["received_at"] = data["sessions"][22]["open"]
        result = observe(data)
        self.assertEqual(result["baseline_pairs"], 15)
        self.assertIsNotNone(result["usual_abs_excess_pp"])
        self.assertIsNotNone(result["relative_volume"])
        data["bars"][2]["received_at"] = data["sessions"][23]["open"]
        result = observe(data)
        self.assertEqual(result["baseline_pairs"], 14)
        self.assertIsNone(result["usual_abs_excess_pp"])
        self.assertIsNone(result["relative_volume"])
        self.assertEqual(result["horizons"]["1"]["stock_return_pct"], 5.)

    def test_non_session_publication_uses_the_last_prior_local_session(self):
        data = prices()
        view = market(data)
        published = view.sessions[20] + timedelta(days=1)
        self.assertNotIn(published, view.sessions)
        result = reaction_prices(view, "XNAS:007.A", "CITY", 25, published)
        self.assertEqual(result["baseline_pairs"], 20)
        self.assertAlmostEqual(result["relative_volume"], 230 / 105)

    def test_split_during_reporting_lag_or_zero_median_never_inflates_relative_volume(self):
        data = prices()
        data["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split",
                            "ex_date": data["sessions"][23]["date"], "known_at": data["sessions"][21]["close"],
                            "numerator": 2, "denominator": 1}]
        result = observe(data)
        self.assertIsNone(result["relative_volume"])
        self.assertIsNotNone(result["usual_abs_excess_pp"])
        self.assertEqual(result["horizons"]["1"]["stock_return_pct"], 5.)
        data["actions"].clear()
        for row in data["bars"][:44:2]:
            row["volume"] = 0
        self.assertIsNone(observe(data)["relative_volume"])

    def test_bounded_cache_reuses_sessions_without_crossing_markets(self):
        data = prices()
        view = market(data)
        cache = {}
        args = "XNAS:007.A", "CITY", 25, view.sessions[22]
        with patch.object(view, "at", wraps=view.at) as calls:
            result = reaction_prices(view, *args, cache=cache)
            result["horizons"]["1"]["stock_return_pct"] = -70.
            self.assertEqual(reaction_prices(view, *args, cache=cache)["horizons"]["1"]["stock_return_pct"], 5.)
            self.assertEqual(calls.call_count, 4)
        data["bars"][50]["close"] = 104
        other = market(data)
        self.assertEqual(reaction_prices(other, *args, cache=cache)["horizons"]["1"]["stock_return_pct"], 4.)
        self.assertLessEqual(len(cache), 4)

    def test_response_requires_a_valid_market_index_and_publication_date(self):
        view = market(prices())
        for index, publication in ((True, view.sessions[22]), (-1, view.sessions[22]), (32, view.sessions[22]),
                                   (25, view.sessions[26]), (25, datetime(2025, 1, 5))):
            with self.subTest(index=index, publication=publication), self.assertRaises(ValueError):
                reaction_prices(view, "XNAS:007.A", "CITY", index, publication)
