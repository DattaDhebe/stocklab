"""The original signal order must survive every funded account's vetoes."""

import unittest

from tests.test_evidence import fixture
from tests.test_funded_cutoff import run_books
from tests.test_horizon_funding import compare, market, offer


class FundingOrderTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=270)
        self.view = market(self.data)
        self.first = offer(self.view, 252)
        self.second = offer(self.view, 253)

    def test_default_schedule_requires_distinct_increasing_calendar_indexes(self):
        batches = {252: [self.first], 253: [self.second]}
        for schedule in ((253, 252), (252, 252, 253), (False, 252), (252.0,), (-1,), (252, 270), bytes([252])):
            with self.subTest(schedule=schedule), self.assertRaisesRegex(ValueError, "schedule"):
                compare(self.view, batches, schedules=schedule)

    def test_calendar_span_and_batch_indexes_cannot_alias_a_signal(self):
        with self.assertRaisesRegex(ValueError, "schedule"):
            run_books(self.view, (252, 253), span=1)
        with self.assertRaisesRegex(ValueError, "schedule"):
            compare(self.view, {252.0: [self.first]}, schedules=(252,))
        case = compare(self.view, {0: []}, schedules=range(1))["scenarios"][0]
        self.assertEqual(case["first_signal"], str(self.view.sessions[0]))

    def test_one_shot_rows_cannot_be_consumed_during_signal_checks(self):
        rows = iter([dict(self.first, original="abstained"), self.first])
        with self.assertRaisesRegex(ValueError, "offer"):
            compare(self.view, {252: rows})

    def test_veto_does_not_hide_an_invalid_or_repeated_original_rank(self):
        rejected = dict(self.first, original="abstained")
        for rank in (0, True, 1.0, 4):
            with self.subTest(rank=rank), self.assertRaisesRegex(ValueError, "rank"):
                compare(self.view, {252: [dict(rejected, rank=rank)]})
        for rank in (1, 2):
            with self.subTest(first_rank=rank), self.assertRaisesRegex(ValueError, "rank"):
                compare(self.view, {252: [dict(rejected, rank=rank), self.first]})

    def test_new_rank_cannot_repeat_a_vetoed_listing_or_issuer(self):
        rejected = dict(self.first, original="abstained", market="kept", peers="kept", refit="kept")
        second = dict(rejected, rank=2, original="kept")
        for flags in ({}, {"peer_momentum": True}, {"recover_sales": True}):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "Duplicate"):
                compare(self.view, {252: [rejected, second]}, **flags)
        ticker = "XNAS:007.B"
        self.data["listings"].append(dict(self.data["listings"][0], ticker=ticker))
        self.data["bars"].extend(dict(bar, ticker=ticker) for bar in self.data["bars"][::2])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            compare(market(self.data), {252: [rejected, dict(second, ticker=ticker)]})

    def test_rejected_original_still_needs_an_explicit_confirmation_decision(self):
        for key, bad in (("original", "unknown"), ("score", None)):
            rejected = dict(self.first, original="abstained")
            rejected[key] = bad
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "judgment"):
                compare(self.view, {252: [rejected]})

    def test_rank_gaps_and_repeated_listings_on_later_dates_remain_valid(self):
        batches = {252: [dict(self.first, rank=3, original="abstained")], 253: [self.second]}
        for case in compare(self.view, batches, schedules=[252, 253])["scenarios"]:
            self.assertEqual(case["planned_dates"], 2)
            self.assertEqual(case["original"]["reserved"], 1)
        partial = market(self.data, 252)
        for case in compare(partial, {252: []}, schedules=(252, 253))["scenarios"]:
            self.assertFalse(case["complete"])
            self.assertEqual(case["last_signal"], str(self.view.sessions[253]))

    def test_funded_order_uses_the_venue_calendar(self):
        for profile in (("XLON", "Europe/London", "GBP"), ("XTKS", "Asia/Tokyo", "JPY"),
                        ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(exchange=profile[0]):
                view = market(fixture(*profile, count=270))
                rows = {i: [offer(view, i)] for i in (252, 254)}
                with self.assertRaisesRegex(ValueError, "schedule"):
                    compare(view, rows, schedules=(254, 252))
                for case in compare(view, rows)["scenarios"]:
                    self.assertEqual((case["first_signal"], case["last_signal"]),
                                     (str(view.sessions[252]), str(view.sessions[254])))
