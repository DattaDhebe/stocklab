"""Distinguish repeated issuers from independent evidence for a forecast."""

import unittest
from unittest.mock import patch

from stock_pick_lab.shortlist import audit_shortlists
from stock_pick_lab.validation import _digest
from tests import test_forecasts, test_shortlist


class ForecastConcentrationTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_one_issuer_repeated_across_dates_is_not_two_issuers(self):
        c = self.case
        c.reserve(253)
        c.reserve(258)
        report = c.review()
        first, last = report["window_audit"]["windows"]
        self.assertNotEqual(first["reservation_id"], last["reservation_id"])
        self.assertIsNone(first["continuity"])
        change = last["continuity"]
        self.assertEqual(change["previous_signal_date"], first["signal_date"])
        self.assertEqual(change["changes"]["calls"]["top_1"]["new_fraction"], 0)
        self.assertEqual(report["window_audit"]["sha256"], _digest([first, last]))
        for name in ("all", "disjoint"):
            section = report[name]
            for arm in ("calls", "rank", "trend", "momentum"):
                for depth in ("top_1", "top_3"):
                    stats = section["listing_continuity"][arm][depth]
                    self.assertEqual((stats["selected_places"], stats["distinct_listings"]), (2, 1))
                    self.assertEqual((stats["retained"], stats["distinct_issuers"]), (1, 1))
                    for cost in ("normal", "doubled"):
                        issuers = section["issuer_outcomes"][cost][arm][depth]
                        self.assertEqual(issuers["completed_issuers"], 1)
                        self.assertEqual(issuers["largest_completed_share_pct"], 100)
                        self.assertEqual(issuers["wins"], section["economics"][cost][arm]["wins"])
                        self.assertIsNone(issuers["omit_one_win_rate_range_pct"])
        compact = c.review(window_limit=1)
        self.assertEqual(compact["window_audit"]["windows"], [last])
        hidden = c.review(window_limit=0)
        for limited in (compact, hidden):
            self.assertEqual(limited["evidence_id"], report["evidence_id"])
            self.assertEqual(limited["disjoint"], report["disjoint"])

    def test_pending_and_abstained_selections_precede_settlement(self):
        c = self.case
        c.reserve(253)
        c.reserve(258, .3)
        early = c.review(258)
        before = early["all"]["listing_continuity"]
        self.assertEqual(before["rank"]["top_3"]["retained"], 1)
        self.assertEqual(before["calls"]["top_3"]["departed"], 1)
        self.assertIsNone(before["calls"]["top_3"]["new_fraction"])
        self.assertEqual(early["all"]["issuer_outcomes"]["normal"]["rank"]["top_3"]["offered"], 1)
        late = c.review()
        self.assertEqual(before, late["all"]["listing_continuity"])
        self.assertEqual(late["all"]["issuer_outcomes"]["normal"]["rank"]["top_3"]["offered"], 2)

    def test_daily_and_disjoint_have_different_predecessors(self):
        c = self.case
        c.prepare("NSE", "Asia/Kolkata", "INR", cadence=1)
        c.reserve(253)
        c.reserve(254)
        report = c.review()
        all_rows = report["all"]["listing_continuity"]["rank"]["top_1"]
        primary = report["disjoint"]["listing_continuity"]["rank"]["top_1"]
        self.assertEqual((all_rows["compared_dates"], primary["compared_dates"]), (1, 0))
        self.assertIsNone(primary["new_fraction"])

    def test_missed_mature_preserves_counts_and_withholds_rates(self):
        self.case.reserve(253)
        report = self.case.review()
        section = report["all"]
        self.assertIsNone(section["economics"])
        counts = section["issuer_outcomes"]["normal"]["rank"]["top_3"]
        self.assertEqual(counts["completed"], 1)
        self.assertIsNone(counts["equal_issuer_win_rate_pct"])
        self.assertIsNone(report["window_audit"]["windows"][-1]["continuity"])

    def test_a_dropped_offer_cannot_disappear_from_the_issuer_counts(self):
        self.case.reserve(253)
        with patch("stock_pick_lab.issuer_outcomes.IssuerOutcomes.add"), self.assertRaisesRegex(ValueError, "issuer"):
            self.case.review(window_limit=0)

    def test_shrinking_to_one_keeps_the_first_selected_listing(self):
        c = test_shortlist.ShortlistTest()
        self.addCleanup(c.doCleanups)
        c.setUp()
        for name in ("B", "C", "D"):
            info = {"ticker": "XNAS:" + name, "issuer": name}
            c.data["listings"].append(dict(c.data["listings"][0], **info))
            c.data["bars"].extend([dict(r, **info) for r in c.data["bars"] if r["ticker"] == c.ticker])
        market = c.market(209)
        first = c.reserve(market)
        last = c.reserve(market, 204, .2)
        ticker = first["shortlists"]["calls"][0]
        last["probabilities"][ticker] = .9
        last["shortlists"]["calls"] = [ticker]
        result = audit_shortlists(market, {c.days[204]: last, c.days[199]: first})["all"]
        stats = result["listing_continuity"]["calls"]["top_3"]
        self.assertEqual((stats["selected_places"], stats["retained"], stats["departed"]), (4, 1, 2))
        self.assertEqual(stats["new_fraction"], 0)
        for cost in ("normal", "doubled"):
            totals = result["issuer_outcomes"][cost]["calls"]
            self.assertEqual(totals["top_3"]["offered"], 4)
            self.assertEqual(totals["top_1"]["offered"], 2)
            self.assertEqual(totals["top_1"]["offered_issuers"], 1)
