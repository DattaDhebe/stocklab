"""Fictional quote receipts, with no broker or provider dependencies."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import DEMO_MARKETS, write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.quotes import review_quotes, write_quote_demo
from tests.test_evidence import fixture

SESSION = date(2025, 1, 5)
END = datetime(2025, 1, 5, 17, tzinfo=UTC)


def stamp(seconds=0, microseconds=0):
    return (END + timedelta(seconds=seconds, microseconds=microseconds)).isoformat()


def reports():
    listing = {"ticker": "XNAS:007.A", "issuer": "CITY"}

    def report(source, price):
        quote = {**listing, "price": price, "received_at": stamp(1), "event_at": stamp()}
        return {"source_id": source, "exchange": "XNAS", "currency": "USD", "unit_scale": 1,
                "calendar_id": "example", "reported_at": stamp(2), "quotes": [quote]}

    return {"format": 1, "synthetic": True, "session": str(SESSION), "compared_at": stamp(5),
            "listings": [listing], "primary": report("first", 100), "secondary": report("second", 102)}


class QuoteTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "quotes.json"
        self.data = fixture(count=1)
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()

    def review(self, data, **kwargs):
        raw = data if isinstance(data, str) else json.dumps(data)
        self.path.write_text(raw, encoding="utf-8")
        before = self.path.read_bytes()
        result = review_quotes(self.market, self.path, **kwargs)
        self.assertEqual(before, self.path.read_bytes())
        self.assertNotIn(str(self.root), json.dumps(result, allow_nan=False))
        return result

    def withheld(self, data, reason):
        result = self.review(data)
        self.assertEqual(result["status"], "withheld")
        row, = result["rows"]
        self.assertIn(reason, row["reasons"])
        self.assertEqual(result["counts"]["compared"], 0)
        for field in ("primary", "secondary", "gap_pct"):
            self.assertIsNone(row[field])

    def test_demos_match_the_declared_venue_and_never_replace_close_or_grant_authority(self):
        for venue in DEMO_MARKETS:
            with self.subTest(venue=venue):
                evidence, quotes = self.root / f"{venue}.evidence", self.root / f"{venue}.quotes"
                write_evidence_demo(evidence, venue)
                demo = write_quote_demo(quotes, venue)
                self.assertEqual(demo["as_of"], "2025-12-31")
                market = load_evidence(evidence, date.fromisoformat(demo["as_of"])).market()
                before = market.evidence.input_id, deepcopy(market.series)
                report = review_quotes(market, quotes)
                self.assertEqual(before, (market.evidence.input_id, market.series))
                self.assertEqual(report["unit_scale"], .01 if venue == "uk" else 1)
                self.assertTrue(report["synthetic"])
                self.assertFalse(report["verified_sources"])
                self.assertFalse(report["verified_price_age"])
                self.assertFalse(report["trading_authority"])
                self.assertFalse(report["replaces_prices"])
                self.assertEqual(report["status"], "discrepancy")
                self.assertEqual(report["counts"], {"requested": 2, "compared": 2, "within_tolerance": 1,
                                                     "discrepancy": 1, "withheld": 0, "receipt_only": 1})
                with self.assertRaises(FileExistsError):
                    write_quote_demo(quotes, venue)
        with self.assertRaises(ValueError):
            write_quote_demo(self.path, "unknown")

    def test_exact_primary_denominator_and_limits_survive_decimal_context_and_json_conversion(self):
        template = json.dumps(reports()).replace('"price": 102', '"price": TOKEN')
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 5, ROUND_DOWN
            for text in ("102", "98", "101.99999999999999999999999999999999",
                         "102.00000000000000000000000000000001", "97.9999999999999999999999999999"):
                with self.subTest(price=text):
                    result = self.review(template.replace("TOKEN", text))
                    expected = "within_tolerance" if 98 <= Decimal(text) <= 102 else "discrepancy"
                    self.assertEqual(result["status"], expected)
                    row, = result["rows"]
                    self.assertEqual(row["ticker"], "XNAS:007.A")
                    self.assertEqual(row["secondary"]["price"], text)
            self.assertEqual(self.review(reports(), max_gap_pct="1.999999999999999999")["status"], "discrepancy")
            self.assertEqual(self.review(reports(), max_gap_pct=0)["status"], "discrepancy")
            self.assertEqual(self.review(reports(), max_gap_pct=100)["status"], "within_tolerance")
        for value in (True, -1, "100.01", float("inf"), "NaN", " 2", "1e9999999"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.review(reports(), max_gap_pct=value)

    def test_receipt_is_not_a_secondary_price_clock(self):
        data = reports()
        data["compared_at"] = stamp(90)
        second = data["secondary"]["quotes"][0]
        second.pop("event_at")
        second["received_at"] = stamp()
        result = self.review(data)
        row, = result["rows"]
        self.assertEqual(result["status"], "within_tolerance")
        self.assertEqual(row["primary"]["event_age_seconds"], 90)
        self.assertEqual(row["secondary"]["receipt_age_seconds"], 90)
        self.assertIsNone(row["secondary"]["event_at"])
        self.assertIsNone(row["secondary"]["event_age_seconds"])
        self.assertEqual(result["counts"]["receipt_only"], 1)
        second["received_at"] = stamp(0, -1)
        self.withheld(data, "secondary_receipt_stale")
        second.update(received_at=stamp(1), event_at=stamp(0, -1))
        self.withheld(data, "secondary_event_stale")
        second["event_at"] = stamp()
        data["compared_at"] = stamp(90, 1)
        self.withheld(data, "primary_event_stale")

    def test_future_stale_impossible_and_off_session_clocks(self):
        for side in ("primary", "secondary"):
            for field, value, reason in (
                ("reported_at", stamp(5, 1), "report_future"),
                ("reported_at", stamp(-895, -1), "report_stale"),
                ("event_at", stamp(0, 1), "event_outside_session"),
                ("event_at", stamp(1, 1), "event_after_receipt"),
                ("received_at", stamp(2, 1), "receipt_after_report"),
                ("received_at", stamp(0, -1), "event_after_receipt"),
            ):
                data = reports()
                source = data[side] if field == "reported_at" else data[side]["quotes"][0]
                source[field] = value
                with self.subTest(side=side, reason=reason):
                    self.withheld(data, side + "_" + reason)
        data = reports()
        data["primary"]["quotes"][0]["event_at"] = "2025-01-05T12:00:00.000000000-05:00"
        self.assertEqual(self.review(data)["status"], "within_tolerance")
        for instant in ("2025-01-05T17:00:00.000000001Z", "2025-01-05T17:00:00", "2025-01-05T17:00:00+00:60"):
            data["primary"]["quotes"][0]["event_at"] = instant
            with self.assertRaises(ValueError):
                self.review(data)

    def test_a_receipt_before_the_open_cannot_substitute_for_an_event(self):
        data = reports()
        opening = -3 * 3600  # The fixture starts with a short session.
        data["compared_at"] = stamp(opening + 5)
        for side in ("primary", "secondary"):
            data[side]["reported_at"] = stamp(opening + 2)
            data[side]["quotes"][0].update(event_at=stamp(opening), received_at=stamp(opening))
        second = data["secondary"]["quotes"][0]
        second.pop("event_at")
        self.assertEqual(self.review(data)["status"], "within_tolerance")
        second["received_at"] = stamp(opening, -1)
        self.withheld(data, "secondary_receipt_before_open")

    def test_a_stale_report_withholds_the_pair_at_completion(self):
        data = reports()
        report = data["primary"]
        report["reported_at"] = stamp(-895)
        report["quotes"][0].update(event_at=stamp(-896), received_at=stamp(-896))
        result = self.review(data)
        self.assertEqual(result["reports"]["primary"]["age_seconds"], 900)
        self.assertNotIn("primary_report_stale", result["rows"][0]["reasons"])
        data["compared_at"] = stamp(5, 1)
        self.withheld(data, "primary_report_stale")

    def test_single_match_required_across_entire_reports_even_for_stale_duplicates(self):
        for side in ("primary", "secondary"):
            data = reports()
            rows = data[side]["quotes"]
            row = rows.pop()
            self.withheld(data, side + "_missing")
            rows.append(dict(row, issuer="OTHER"))
            self.withheld(data, side + "_issuer_mismatch")
            for shadow in (row, dict(row, issuer="OTHER"), dict(row, received_at=stamp(-901))):
                for pair in ((shadow, row), (row, shadow)):
                    rows[:] = pair
                    self.withheld(data, side + "_duplicate")
        data = reports()
        data["listings"].append(data["listings"][0])
        with self.assertRaises(ValueError):
            self.review(data)

    def test_listing_at_the_comparison_and_calendar_are_required(self):
        listings = self.data["listings"]
        listings.append(dict(listings[0], issuer="NEW", known_at=stamp(5, 1)))
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()
        self.assertEqual(self.review(reports())["status"], "within_tolerance")
        listings[-1]["known_at"] = stamp(5)
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()
        self.withheld(reports(), "listing_ambiguous")
        listings.pop()
        listings[0]["known_at"] = stamp(5, 1)
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()
        self.withheld(reports(), "listing_unknown")
        listings[0].update(known_at=stamp(-900), eligible=False)
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()
        self.withheld(reports(), "listing_ineligible")
        listings[0]["eligible"] = True
        self.data["sessions"][0].update(calendar_known_at=stamp(-900), calendar_expires_at=stamp(5))
        self.market = Evidence(_Manifest(self.data), SESSION, None).market()
        self.withheld(reports(), "calendar_unavailable")

    def test_malformed_or_incompatible_reports_do_not_compare(self):
        for key, value in (("currency", "GBP"), ("unit_scale", .01), ("calendar_id", "other"),
                           ("exchange", "NSE"), ("source_id", "FIRST"), ("source_id", "/private/path")):
            data = reports()
            data["secondary"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review(data)
        for key, value in (("format", True), ("session", "2025-01-06"), ("listings", []),
                           ("compared_at", stamp(301)), ("synthetic", 1), ("path", "invalid")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review({**reports(), key: value})
        for value in ("0", "-1", "true", "NaN", "Infinity", '"101"', "1e-9999999", "1e9999999", "101,\"price\":100"):
            with self.subTest(price=value), self.assertRaises(ValueError):
                self.review(json.dumps(reports()).replace('"price": 102', '"price": ' + value))
        data = reports()
        del data["primary"]["quotes"][0]["event_at"]
        with self.assertRaises(ValueError):
            self.review(data)
        with self.assertRaises(ValueError):
            self.review(" " * (4 * 1024 * 1024) + json.dumps(reports()))
