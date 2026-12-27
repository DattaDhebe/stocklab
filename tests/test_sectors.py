"""Point-in-time classifications for fictional share classes and issuers."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from itertools import permutations

from stock_pick_lab.sectors import parse_reviews, visible_reviews

TICKER = "XTKS:007.A"
NOW = datetime(2025, 1, 8, 6, 1, tzinfo=UTC)


def stamp(seconds, micros=0):
    return (NOW + timedelta(seconds=seconds, microseconds=micros)).isoformat()


def review(**changes):
    return {"ticker": TICKER, "issuer": "CITY", "sector": "services", "sector_index": "INDEX:SERVICE",
            "received_at": stamp(-30), "reviewed_at": stamp(0), "expires_at": stamp(60), **changes}


def project(rows, seconds=0, micros=0):
    cutoff = NOW + timedelta(seconds=seconds, microseconds=micros)
    return visible_reviews(parse_reviews(rows, "XTKS"), cutoff, {TICKER: "CITY"})


class SectorReviewTests(unittest.TestCase):
    def test_no_future_information_in_pending_receipts_or_digest_order(self):
        changed = review(sector="banking", sector_index="INDEX:BANK", reviewed_at=stamp(4), expires_at=stamp(900))
        self.assertEqual(project([changed], -30, -1), project([]))
        pending = project([review()], -30)
        self.assertEqual(pending[0], {TICKER: ("pending", None, None)})
        self.assertEqual(pending, project([changed], -30))
        self.assertEqual(pending, project([review(), changed], -1))
        text = json.dumps(pending[1], default=str)
        self.assertNotIn("services", text)
        self.assertNotIn("INDEX:SERVICE", text)
        self.assertNotIn(str(NOW), text)
        self.assertIn(TICKER, text)
        self.assertNotEqual(pending[1], project([review()])[1])
        self.assertNotEqual(project([review()])[1], project([review(expires_at=stamp(61))])[1])

    def test_half_open_review_and_no_fallback_after_supersession(self):
        old = review()
        new = review(received_at=stamp(1), reviewed_at=stamp(2), expires_at=stamp(4), sector="chemicals")
        del new["sector_index"]
        future = review(received_at=stamp(3), reviewed_at=stamp(6), sector="construction")
        for rows in permutations((old, new, future)):
            for seconds, micros, expected in (
                (0, -1, ("pending", None, None)), (0, 0, ("current", "services", "INDEX:SERVICE")),
                (2, -1, ("current", "services", "INDEX:SERVICE")), (2, 0, ("current", "chemicals", None)),
                (4, -1, ("current", "chemicals", None)), (4, 0, ("expired", None, None)),
                (6, 0, ("current", "construction", "INDEX:SERVICE")),
            ):
                with self.subTest(time=(seconds, micros)):
                    self.assertEqual(project(list(rows), seconds, micros)[0], {TICKER: expected})

    def test_conflict_is_order_independent_and_only_a_later_review_resolves_it(self):
        original = review()
        later = review(received_at=stamp(-20), reviewed_at=stamp(80), expires_at=stamp(90))
        for change in ({"sector": "power"}, {"sector_index": "INDEX:OTHER"}, {"expires_at": stamp(10)}):
            other = review(**change)
            expected = project([original, other, later], 15)
            self.assertEqual(expected[0], {TICKER: ("conflict", None, None)})
            for rows in permutations((original, other, later)):
                self.assertEqual(project(list(rows), 15), expected)
                self.assertEqual(project(list(rows), 80)[0][TICKER], ("current", "services", "INDEX:SERVICE"))
        no_index = review()
        del no_index["sector_index"]
        self.assertEqual(project([original, no_index])[0][TICKER], ("conflict", None, None))

    def test_identity_and_receipt_history_remain_separate(self):
        other = review(issuer="NEW", sector="other")
        alt = review(ticker="XTKS:007.B", sector="materials")
        states, visible = project([other, alt])
        self.assertEqual(states, {})
        self.assertEqual(len(visible), 2)
        self.assertEqual(project([other, alt, review()])[0], project([review()])[0])
        received = review(received_at=stamp(-2))
        states, visible = project([review(), received])
        self.assertEqual(states[TICKER][0], "current")
        self.assertEqual(len(visible), 2)

    def test_immutable_normalized_claims_and_exact_duplicates(self):
        same = review(ticker="xtks:007.a", sector_index="index:service",
                      received_at="2025-01-08T15:00:30.000000000+09:00")
        records = parse_reviews([review(), same, review()], "XTKS")
        row, = records
        self.assertEqual(row.ticker, TICKER)
        self.assertEqual(row.received_at, NOW - timedelta(seconds=30))
        self.assertEqual(row.sector_index, "INDEX:SERVICE")
        with self.assertRaises(AttributeError):
            row.sector = "modified"
        self.assertEqual(project([review(), same]), project([review()]))
        self.assertEqual(project([review(received_at=stamp(0))])[0][TICKER][0], "current")

    def test_schema_identity_and_clock_errors_fail_before_projection(self):
        for key in set(review()) - {"sector_index"}:
            row = review()
            del row[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse_reviews([row], "XTKS")
        for bad in (None, {}, ["string"], [review(unknown=1)], [review(ticker="NSE:007.A")],
                    [review(ticker="INDEX:007.A")], [review(ticker="INVALID")], [review(ticker=7)],
                    [review(issuer=None)], [review(sector="")], [review(sector_index="XTKS:BAD")],
                    [review(sector_index=23)], [review(received_at=stamp(0, 1))],
                    [review(expires_at=stamp(0))], [review(expires_at=stamp(0, -1))]):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                parse_reviews(bad, "XTKS")
        for key in ("received_at", "reviewed_at", "expires_at"):
            for text in ("2025-01-08T06:01:00.000000001Z", "2025-01-08T06:01:00", "2025-01-08T06:01:00+05:60"):
                with self.subTest(key=key, text=text), self.assertRaises(ValueError):
                    parse_reviews([review(**{key: text})], "XTKS")
        with self.assertRaises(ValueError):
            visible_reviews(parse_reviews([review()], "XTKS"), NOW.replace(tzinfo=None), {TICKER: "CITY"})
