"""Sector changes must never edit listing identity or old decisions."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.picks import pick_stocks
from tests.test_evidence import fixture


def review(data, start, ready, expires):
    days = data["sessions"]
    return {"ticker": data["listings"][0]["ticker"], "issuer": "CITY", "sector": "materials",
            "sector_index": "INDEX:ORE", "received_at": days[start]["decision"],
            "reviewed_at": days[ready]["decision"], "expires_at": days[expires]["decision"]}


def view(data, index):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), None)


class SectorViewTests(unittest.TestCase):
    def test_sector_votes_and_index_prices_start_at_review_and_stop_at_expiry(self):
        for exchange, zone, currency in (("NSE", "Asia/Kolkata", "INR"), ("XLON", "Europe/London", "GBP"),
                                         ("XNAS", "America/New_York", "USD"), ("XTKS", "Asia/Tokyo", "JPY")):
            data = fixture(exchange, zone, currency)
            before = view(data, 199)
            data["sector_reviews"] = [review(data, 200, 201, 202)]
            data["bars"].extend([dict(row, ticker="INDEX:ORE", issuer="ORE")
                                 for row in data["bars"] if row["ticker"] == "INDEX:LOCAL"])
            with self.subTest(exchange=exchange):
                original = view(data, 199)
                self.assertEqual(original.input_id, before.input_id)
                self.assertEqual(original.market().candidates(199), before.market().candidates(199))
                self.assertNotIn("INDEX:ORE", view(data, 200).received)
                latest = view(data, 204).market()
                for i, state in ((200, "pending"), (201, "current"), (202, "expired")):
                    row, = latest.candidates(i)
                    self.assertEqual(row["sector_review"], state)
                    self.assertEqual(row["status"], "WATCH")
                    self.assertEqual(row["sector"], "materials" if state == "current" else None)
                    self.assertEqual(row["sector_index"], "INDEX:ORE" if state == "current" else None)
                    strength = row["features"]["sector_relative_strength_63_pct"]
                    if state == "current":
                        self.assertAlmostEqual(strength, 0)
                    else:
                        self.assertIsNone(strength)
                self.assertEqual(latest.health()["evidence"]["sector_reviews"]["expired"], 1)

    def test_agent_can_compare_sector_change_and_find_reviews_still_missing(self):
        data = fixture()
        data["sector_reviews"] = [review(data, 200, 201, 203)]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sector.evidence.json"
            path.write_text(json.dumps(data))
            cli = parser()
            args = ["pick-stocks", "--evidence", str(path), "--as-of", data["sessions"][201]["date"]]
            picks = run(cli.parse_args(args + ["--sector-review", "current"]))
            pick, = picks["matches"]
            self.assertEqual(pick["current"]["sector_review"], "current")
            self.assertEqual(pick["current"]["sector"], "materials")
            self.assertEqual(pick["previous"]["sector_review"], "pending")
            self.assertIsNone(pick["previous"]["sector"])
            self.assertEqual(picks["matched"], 1)
            self.assertEqual(pick_stocks(view(data, 203).market(), sector_review="expired")["matched"], 1)
            self.assertEqual(pick_stocks(view(data, 203).market(), sector_review="current")["matched"], 0)
            self.assertEqual(pick_stocks(view(data, 199).market(), sector_review="unreviewed")["matched"], 1)
            with self.assertRaises(ValueError):
                pick_stocks(view(data, 203).market(), sector_review="validated")

    def test_review_filter_explains_excluded_listings_without_recommending_an_entry(self):
        data = fixture("NSE", "Asia/Kolkata", "INR")
        data["sector_reviews"] = [review(data, 200, 201, 203)]
        data["listings"][0]["eligible"] = False
        market = view(data, 201).market()
        self.assertEqual(pick_stocks(market)["matched"], 0)
        result = pick_stocks(market, sector_review="current")
        self.assertEqual(result["matched"], 1)
        row = result["matches"][0]["current"]
        self.assertEqual(row["screen_status"], "NO_TRADE")
        self.assertIn("listing_ineligible", row["reasons"])
        self.assertIsNone(row["levels"])

    def test_collection_retries_and_protects_exhausted_index_history(self):
        data = fixture()
        data["sector_reviews"] = [review(data, 200, 201, 202)]
        with TemporaryDirectory() as folder:
            base, batch, dest = [Path(folder) / p for p in ("base", "batch", "next")]
            base.write_text(json.dumps(data))
            batch.write_text(json.dumps(data))
            self.assertEqual(extend_evidence(base, batch, dest)["added"], 0)
            # An index added after expiry can still change the sector signal at decision 201.
            data["bars"].extend([dict(row, ticker="INDEX:ORE", issuer="ORE")
                                 for row in data["bars"] if row["ticker"] == "INDEX:LOCAL"])
            batch.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "earlier decision"):
                extend_evidence(base, batch, Path(folder) / "fork")
