"""Cross-venue concentration from fictional, explicitly linked holdings."""

import json
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.exposure import portfolio_exposure
from tests.test_evidence import fixture

NOW = "2025-01-06T21:30:00Z"
EARLY = "2025-01-02T11:00:00Z"


class ExposureTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.plan = {
            "version": 1, "positions_at": NOW, "basis": "raw_close", "base_currency": "USD",
            "positions": [], "links": [], "fx": [],
        }
        self.sources = {}
        for exchange, zone, currency, scale, qty, rate in (
            ("XNAS", "America/New_York", "USD", 1, 1, 1),
            ("XLON", "Europe/London", "GBP", .01, 100, 1.25),
            ("XTKS", "Asia/Tokyo", "JPY", 1, 100, .01),
            ("NSE", "Asia/Kolkata", "INR", 1, 100, .02),
        ):
            data = fixture(exchange, zone, currency, scale, count=3)
            data["source_id"] = "sample-" + exchange
            data["bars"][2].update(low=99, open=100, high=101, close=100)
            self.sources[exchange] = data
            key = {"ticker": exchange + ":007.A", "issuer": "CITY"}
            self.plan["positions"].append({**key, "quantity": qty})
            self.plan["links"].append({
                **key, "source_id": data["source_id"],
                "global_issuer": "PARENT" if exchange in ("XNAS", "XLON") else exchange,
                "from": "2025-01-01", "through": "2025-01-31", "received_at": EARLY,
                "verified_at": EARLY, "verified_by_user": True,
            })
            if currency != "USD":
                self.plan["fx"].append({
                    "currency": currency, "base_currency": "USD", "source_id": "daily-fx",
                    "rate": rate, "observed_at": "2025-01-06T20:30:00Z", "received_at": NOW,
                })

    def report(self, *, as_of=NOW, duplicate=False):
        path = self.root / "plan.json"
        path.write_text(json.dumps(self.plan), encoding="utf-8")
        files = []
        for venue, data in self.sources.items():
            source = self.root / f"{venue}.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            files.append(source)
        if duplicate:
            files.append(files[0])
        output = portfolio_exposure(path, files, as_of)
        self.assertNotIn(str(self.root), json.dumps(output, allow_nan=False))
        return output

    def check_withheld(self, reason, **kwargs):
        report = self.report(**kwargs)
        self.assertEqual(report["status"], "withheld")
        self.assertIn(reason, [r["reason"] for r in report["positions"]])
        for key in ("total_value", "issuers", "largest_issuer_pct"):
            self.assertIsNone(report[key])

    def test_one_instant_raw_prices_quote_scale_and_dated_global_identity(self):
        result = self.report()
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["synthetic"])
        self.assertEqual(Decimal(result["total_value"]), 525)
        self.assertEqual(len(result["issuers"]), 3)
        first = result["issuers"][0]
        self.assertEqual(first["global_issuer"], "PARENT")
        self.assertEqual(first["tickers"], ["XLON:007.A", "XNAS:007.A"])
        self.assertEqual(Decimal(first["value"]), 225)
        self.assertAlmostEqual(result["largest_issuer_pct"], 225 / 525 * 100, places=5)
        self.assertEqual({r["session"] for r in result["positions"]}, {"2025-01-06"})
        self.assertEqual(result, self.report(as_of="2025-01-07T03:00:00+05:30"))

    def test_late_fx_or_bar_revisions_cannot_change_prior_mark(self):
        initial = self.report()
        later = "2025-01-06T21:30:01Z"
        rate = self.plan["fx"][0]
        self.plan["fx"].append(dict(rate, rate=9, observed_at=NOW, received_at=later))
        bars = self.sources["XTKS"]["bars"]
        bars.append(dict(bars[2], close=101, revision=1, received_at=later))
        self.assertEqual(initial, self.report())
        self.plan["positions_at"] = later
        self.assertEqual(Decimal(self.report(as_of=later)["total_value"]), 1301)

    def test_do_not_use_conflicting_or_stale_fx(self):
        rate = self.plan["fx"][0]
        self.plan["fx"].append(dict(rate, rate=1.1))
        self.check_withheld("fx_conflict")
        self.plan["fx"].pop()
        rate["observed_at"] = EARLY
        self.check_withheld("fx_stale")
        rate["received_at"] = "2025-01-07T00:00:00Z"
        self.check_withheld("fx_missing")

    def test_issuer_verification_and_coverage_are_mandatory(self):
        link = self.plan["links"][0]
        self.plan["links"].append(dict(link, global_issuer="OTHER"))
        self.check_withheld("link_conflict")
        self.plan["links"].pop()
        for change in ({"verified_by_user": False}, {"source_id": "different"},
                       {"through": "2025-01-05"}, {"verified_at": "2025-01-07T00:00:00Z"},
                       {"issuer": "wrong-owner"}):
            with self.subTest(change=change):
                self.plan["links"][0] = {**link, **change}
                self.check_withheld("link_unverified")

    def test_repeated_positions_venues_and_price_disagreements(self):
        self.check_withheld("duplicate_venue", duplicate=True)
        self.plan["positions"].append(self.plan["positions"][0])
        self.check_withheld("duplicate_position")
        self.plan["positions"].pop()
        bars = self.sources["XLON"]["bars"]
        bars.append(dict(bars[2], close=101))
        self.check_withheld("close_unavailable")
        del self.sources["NSE"]
        self.check_withheld("missing_venue")

    def test_mapping_changes_across_local_midnight_or_same_issuer_classes(self):
        tokyo = self.plan["links"][2]
        self.plan["links"].append({**tokyo, "from": "2025-01-07", "global_issuer": "OTHER"})
        self.check_withheld("link_conflict")
        self.plan["links"].pop()
        tokyo["through"] = "2025-01-06"
        self.check_withheld("link_unverified")
        tokyo["through"] = "2025-01-31"
        local = self.sources["XNAS"]
        alias = "XNAS:007.B"
        local["listings"].append(dict(local["listings"][0], ticker=alias))
        local["bars"].append(dict(local["bars"][2], ticker=alias))
        self.plan["positions"].append(dict(self.plan["positions"][0], ticker=alias))
        self.plan["links"].append(dict(self.plan["links"][0], ticker=alias, global_issuer="OTHER"))
        self.check_withheld("link_conflict")

    def test_source_mix_missing_inventory_and_inconsistent_clocks(self):
        local = self.sources["NSE"]
        local["synthetic"] = False
        self.check_withheld("mixed_evidence")
        local["synthetic"] = True
        del local["sessions"][1]["actions_reviewed_at"]
        self.check_withheld("actions_unknown")
        self.plan["links"][0]["received_at"] = NOW
        with self.assertRaisesRegex(ValueError, "identity"):
            self.report()
        self.plan["links"][0]["received_at"] = EARLY
        self.plan["fx"][0]["received_at"] = EARLY
        with self.assertRaisesRegex(ValueError, "FX"):
            self.report()

    def test_missing_or_incomplete_session_has_no_prior_price_fallback(self):
        bars = self.sources["XNAS"]["bars"]
        bars[2]["received_at"] = "2025-01-06T22:00:00Z"
        self.check_withheld("close_unavailable")
        self.plan["max_price_age_hours"] = 12
        self.check_withheld("close_stale")
        earlier = "2025-01-06T21:02:00Z"
        self.plan["positions_at"] = earlier
        self.check_withheld("session_pending", as_of=earlier)

    def test_invalid_inputs_do_not_expand_scope(self):
        for clock in ("2025-01-06", "2025-01-06T21:30:00", "2025-01-06T21:30:00+01:90",
                      (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()):
            with self.subTest(clock=clock), self.assertRaises(ValueError):
                self.report(as_of=clock)
        for field, change in (("basis", "total_return"), ("max_price_age_hours", 25),
                              ("max_fx_age_hours", False), ("files", ["distractor.json"])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.plan[field] = change
                self.report()
            self.plan.pop(field)
            self.plan["basis"] = "raw_close"
        for qty in (0, -1, True, 1.5):
            self.plan["positions"][0]["quantity"] = qty
            with self.subTest(qty=qty), self.assertRaises(ValueError):
                self.report()
