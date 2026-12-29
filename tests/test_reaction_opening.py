"""Check the same opening on both sides of a disclosure comparison."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.reactions import review_reactions
from tests.test_reaction_prices import market, observe, prices


def news(data, start=25, key="notice"):
    stamp = data["sessions"][start - 1]["close"]
    stock = data["listings"][0]
    data["sentiment"].append({"ticker": stock["ticker"], "issuer": stock["issuer"], "id": key, "score": .2,
                              "published_at": stamp, "received_at": stamp})
    return data


def summary(review, width="1", clock="available"):
    return review[clock]["sentiment"]["spacing"][width]["kept"]["horizons"][width]


class OpeningTests(unittest.TestCase):
    def test_shared_open_and_end_prices_on_four_venues(self):
        for profile in ((), ("XLON", "Europe/London", "GBP", .01), ("XTKS", "Asia/Tokyo", "JPY", 1),
                        ("NSE", "Asia/Kolkata", "INR", 1)):
            data = prices(*profile)
            data["bars"][51]["open"] = 97
            result = observe(data)
            for key, stock, index in (("1", 105, 101), ("3", 99, 98), ("5", 112, 104)):
                pair = result["opening_pairs"][key]
                self.assertEqual(pair["gap_excess_pp"], 6.)
                self.assertEqual(pair["stock_gap_pct"], 3.)
                self.assertEqual(pair["benchmark_gap_pct"], -3.)
                self.assertAlmostEqual(pair["stock_from_open_pct"], 100 * (stock / 103 - 1))
                self.assertAlmostEqual(pair["benchmark_from_open_pct"], 100 * (index / 97 - 1))
                self.assertAlmostEqual(pair["open_excess_pp"], 100 * (stock / 103 - index / 97))
                self.assertAlmostEqual(result["horizons"][key]["excess_pp"], stock - index)

    def test_pair_availability_tracks_all_prices_and_session_decisions(self):
        data = prices()
        sessions = data["sessions"]
        cutoff = datetime.fromisoformat(sessions[27]["decision"]) - timedelta(microseconds=1)
        self.assertIsNone(observe(data, end=27, cutoff=cutoff)["opening_pairs"]["3"])
        data["bars"].append(dict(data["bars"][51], revision=1, open=97, received_at=sessions[26]["open"]))
        out = observe(data)
        self.assertEqual(out["opening_pairs"]["1"]["benchmark_gap_pct"], 0.)
        self.assertEqual(out["opening_pairs"]["3"]["benchmark_gap_pct"], -3.)
        del data["bars"][53]
        out = observe(data)
        self.assertIsNone(out["opening_pairs"]["3"])
        self.assertIsNone(out["opening_pairs"]["5"])
        self.assertEqual(out["horizons"]["5"]["stock_return_pct"], 12.)
        self.assertIsNotNone(out["opening_pairs"]["1"])

    def test_overlapping_starts_disputes_and_late_records_stay_separate(self):
        data = news(news(news(prices()), 25, "duplicate"), 26, "other")
        data["bars"][51]["open"] = 97
        data["bars"][52].update(open=108, high=109, close=106)
        data["sentiment"][0]["received_at"] = data["sessions"][25]["open"]
        report = review_reactions(market(data))
        row = summary(report, clock="publication")
        self.assertEqual((row["paired"], row["beat_benchmark"]), (2, 2))
        result = row["opening_comparison"]
        self.assertEqual((result["issuers"], result["start_dates"]), (1, 2))
        self.assertEqual((result["lost_lead"], result["gained_lead"], result["beat_from_open"]), (2, 0, 0))
        self.assertEqual(summary(report, "3", "publication")["paired"], 1)
        self.assertEqual(summary(report, "1", "available")["paired"], 2)
        compact = review_reactions(market(data), detail_limit=0)
        self.assertEqual(report["review_id"], compact["review_id"])
        self.assertEqual(row, summary(compact, clock="publication"))
        broken = news(prices())
        broken["sentiment"].append(dict(broken["sentiment"][0], score=-.5,
                                         received_at=broken["sessions"][30]["open"]))
        row = summary(review_reactions(market(broken)))
        self.assertEqual(row["paired"], 0)
        self.assertIsNone(row["opening_comparison"]["median_open_excess_pp"])

    def test_laggard_becomes_leader_and_exact_tie_is_not_a_win(self):
        data = news(prices())
        data["bars"][50].update(open=95, close=100)
        report = review_reactions(market(data))
        self.assertEqual(summary(report)["opening_comparison"]["gained_lead"], 1)
        data["bars"][50].update(open=100, close=101)
        row = summary(review_reactions(market(data)))
        self.assertEqual(row["opening_comparison"]["median_open_excess_pp"], 0.)
        self.assertEqual(row["opening_comparison"]["beat_from_open"], 0)
        self.assertEqual(row["opening_comparison"]["gained_lead"], 0)

    def test_schema_rejects_changed_classification_on_the_same_groups(self):
        from stock_pick_lab.tool_results import Reactions

        report = review_reactions(market(news(prices())))
        self.assertEqual(Reactions.model_validate(report).model_dump(), report)
        summary(report)["opening_comparison"]["lost_lead"] += 1
        with self.assertRaisesRegex(ValueError, "opening comparison"):
            Reactions.model_validate(report)

    def test_chart_uses_whole_sample_and_rejects_modified_or_existing_files(self):
        with TemporaryDirectory() as tmp:
            data = news(prices())
            source, chart = Path(tmp, "data.json"), Path(tmp, "result.html")
            source.write_text(json.dumps(data), encoding="utf8")
            args = parser().parse_args(["review-reactions", "--evidence", str(source), "--as-of",
                                        data["sessions"][-1]["date"], "--reaction-limit", "0",
                                        "--reaction-dashboard", str(chart)])
            report = run(args)
            self.assertEqual(report["available"]["sentiment"]["details"], [])
            html = chart.read_text(encoding="utf8")
            self.assertIn("Previous close", html)
            self.assertIn("First open", html)
            self.assertIn("Synthetic", html)
            self.assertNotIn("XNAS:007.A", html)
            self.assertNotIn("<script", html)
            with self.assertRaises(FileExistsError):
                run(args)
            from stock_pick_lab.reaction_dashboard import write_reaction_dashboard
            bad = deepcopy(report)
            summary(bad)["opening_comparison"]["beat_from_open"] += 1
            with self.assertRaises(ValueError):
                write_reaction_dashboard(bad, Path(tmp, "new.html"))
            self.assertFalse(Path(tmp, "new.html").exists())
