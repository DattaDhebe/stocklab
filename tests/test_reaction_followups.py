"""Check disclosure overlap on the actual event clocks of synthetic local calendars."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.reactions import review_reactions
from tests.test_evidence import fixture


def _stamp(data, day, field="open", micros=0):
    stamp = datetime.fromisoformat(data["sessions"][day][field])
    return (stamp + timedelta(microseconds=micros)).isoformat()


def _news(data, key, at, **extra):
    data["sentiment"].append({
        "issuer": "CITY", "ticker": data["listings"][0]["ticker"], "score": .1,
        "id": key, "published_at": at, "received_at": at, **extra,
    })


def _filing(data, at, **extra):
    data["filings"].append({
        "issuer": "CITY", "ticker": data["listings"][0]["ticker"], "currency": data["currency"],
        "scope": "group", "basis": "cash", "period": "quarter", "period_end": "2024-12-31",
        "published_at": at, "received_at": at, "reviewed_at": at, **extra,
    })


def _review(data, end=-1, limit=20):
    day = date.fromisoformat(data["sessions"][end]["date"])
    return review_reactions(Evidence(_Manifest(data), day, None).market(), detail_limit=limit)


def _follow(sample, width, index=0):
    return sample["details"][index]["horizons"][str(width)]["follow_up"]


class ReactionFollowupTests(unittest.TestCase):
    def test_conflicting_co_report_prevents_a_single_report_claim_on_its_own_clock(self):
        for receipt in (7, 8):
            with self.subTest(receipt=receipt):
                data = fixture(count=18)
                _news(data, "first", _stamp(data, 7, micros=-100))
                for score in (-.9, .9):
                    _news(data, "disputed", _stamp(data, 7, micros=-10),
                          received_at=_stamp(data, receipt, micros=-10), score=score)
                _filing(data, _stamp(data, 7, micros=-50))
                report = _review(data)
                self.assertEqual(report["claims"]["unassignable"], 1)
                for clock in ("publication", "available"):
                    news = report[clock]["sentiment"]
                    self.assertEqual((news["reports"], news["groups"]), (1, 1))
                    self.assertEqual(news["spacing"]["1"]["kept"]["groups"], 1)
                    self.assertEqual(news["details"][0]["horizons"]["1"]["status"], "priced")
                    # Only a co-report of this source type can change the
                    # starting count. A later receipt can affect a longer window.
                    same_start = clock == "publication" or receipt == 7
                    self.assertEqual(_follow(news, 1)["status"], "uncertain" if same_start else "none_observed")
                    self.assertEqual(news["follow_ups"]["1"]["single_report"]["groups"], int(not same_start))
                    self.assertEqual(_follow(news, 3)["status"], "uncertain")
                    self.assertEqual(_follow(report[clock]["filings"], 1)["status"], "none_observed")

    def test_other_disputed_start_does_not_taint_next_window(self):
        data = fixture(count=18)
        _news(data, "first", _stamp(data, 7, micros=-100))
        for score in (-.9, .9):
            _news(data, "disputed", _stamp(data, 6, micros=-1), score=score)
        sample = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(sample, 5)["status"], "none_observed")
        self.assertEqual(sample["follow_ups"]["5"]["single_report"]["groups"], 1)

    def test_fifth_open_is_inside_first_window_even_when_both_starts_are_kept(self):
        data = fixture(count=38)
        _news(data, "initial", _stamp(data, 24, micros=-1))
        _news(data, "later", _stamp(data, 28))
        sample = _review(data)["available"]["sentiment"]
        self.assertEqual([r["start"] for r in sample["details"]],
                         [data["sessions"][i]["date"] for i in (24, 29)])
        self.assertEqual(sample["spacing"]["5"]["excluded"]["groups"], 0)
        self.assertEqual(_follow(sample, 3)["status"], "none_observed")
        self.assertEqual(_follow(sample, 5)["status"], "observed")
        self.assertEqual(_follow(sample, 5, 1)["status"], "none_observed")
        table = sample["follow_ups"]["5"]
        self.assertEqual(table["all"]["groups"], 2)
        self.assertEqual(table["observed"]["groups"], 1)
        self.assertEqual(table["single_report"]["groups"], 1)

    def test_actual_half_open_session_bounds_and_utc_across_venues(self):
        profiles = [(), ("XLON", "Europe/London", "GBP", .01), ("XTKS", "Asia/Tokyo", "JPY"),
                    ("NSE", "Asia/Kolkata", "INR")]
        for profile in profiles:
            with self.subTest(profile=profile):
                data = fixture(*profile, count=14)
                _news(data, "initial", _stamp(data, 4, micros=-2))
                _news(data, "also_before", _stamp(data, 4, micros=-1))
                _news(data, "exact_open", _stamp(data, 4))
                _news(data, "last_instant", _stamp(data, 4, "close", -1))
                _news(data, "exact_close", _stamp(data, 4, "close"))
                sample = _review(data)["available"]["sentiment"]
                self.assertEqual(sample["details"][0]["reports"], 2)
                first = _follow(sample, 1)
                self.assertEqual(first["status"], "observed")
                self.assertIs(first["complete"], True)
                self.assertEqual((first["sentiment"], first["filings"]), (2, 0))
                actual = datetime.fromisoformat(first["first_at"])
                self.assertEqual(actual.utcoffset(), timedelta(0))
                self.assertEqual(actual, datetime.fromisoformat(_stamp(data, 4)).astimezone(UTC))
                # A first-day close is inside the longer windows.
                self.assertEqual(_follow(sample, 3)["sentiment"], 3)

    def test_filing_review_and_news_verification_move_availability_only_once_visible(self):
        data = fixture(count=16)
        _news(data, "first", _stamp(data, 3, micros=-1))
        _filing(data, _stamp(data, 3), reviewed_at=_stamp(data, 6))
        _news(data, "delayed", _stamp(data, 3, micros=1), verification_received_at=_stamp(data, 5, "close"))
        # Neither late report belongs to the earlier evidence projection, even by publication.
        early = _review(data, end=4)
        for clock in ("publication", "available"):
            first = _follow(early[clock]["sentiment"], 1)
            self.assertEqual(first["status"], "none_observed")
            self.assertIsNone(first["first_at"])
            self.assertEqual((first["filings"], first["sentiment"]), (0, 0))
        final = _review(data)
        published = _follow(final["publication"]["sentiment"], 1)
        self.assertEqual((published["filings"], published["sentiment"]), (1, 1))
        self.assertEqual(datetime.fromisoformat(published["first_at"]), datetime.fromisoformat(_stamp(data, 3)))
        available = final["available"]["sentiment"]
        self.assertEqual(_follow(available, 3)["status"], "none_observed")
        late = _follow(available, 5)
        self.assertEqual((late["filings"], late["sentiment"]), (1, 1))
        self.assertEqual(datetime.fromisoformat(late["first_at"]), datetime.fromisoformat(_stamp(data, 5, "close")))

    def test_duplicate_and_revision_ids_do_not_inflate_followups_or_create_self_followups(self):
        data = fixture(count=16)
        start = _stamp(data, 3, micros=-1)
        _filing(data, start)
        _filing(data, start, revision=1, reviewed_at=_stamp(data, 4), received_at=_stamp(data, 4))
        later = _stamp(data, 4, micros=1)
        _news(data, "later", later)
        _news(data, "later", later)
        _news(data, "later", later, revision=1, score=-.5, received_at=_stamp(data, 5))
        report = _review(data)
        self.assertEqual(report["claims"]["unique"], 2)
        for clock in ("publication", "available"):
            follow = _follow(report[clock]["filings"], 3)
            self.assertEqual(follow["status"], "observed")
            self.assertEqual((follow["filings"], follow["sentiment"]), (0, 1))
            self.assertEqual(datetime.fromisoformat(follow["first_at"]), datetime.fromisoformat(later))
            self.assertEqual(_follow(report[clock]["sentiment"], 3)["status"], "none_observed")

    def test_same_issuer_different_listing_and_same_listing_different_issuer_are_excluded(self):
        data = fixture(count=16)
        _news(data, "first", _stamp(data, 3, micros=-1))
        _news(data, "reassigned", _stamp(data, 4), issuer="NEW")
        _filing(data, _stamp(data, 5), ticker="XNAS:SECOND")
        first = _follow(_review(data)["available"]["sentiment"], 5)
        self.assertEqual(first["status"], "none_observed")
        self.assertIs(first["complete"], True)
        self.assertIsNone(first["first_at"])
        self.assertEqual((first["filings"], first["sentiment"]), (0, 0))

    def test_skipped_unpriced_start_and_missing_benchmark_do_not_change_the_event(self):
        data = fixture(count=16)
        _news(data, "initial", _stamp(data, 3, micros=-1))
        _news(data, "skipped", _stamp(data, 4, micros=-1))
        original = _review(data)["available"]["sentiment"]
        self.assertNotIn(5, original["details"][1]["retained_at"])
        self.assertEqual(_follow(original, 5)["status"], "observed")
        # The next group's final session has no stock quote. The first is missing its index.
        del data["bars"][2 * 8]
        del data["bars"][2 * 6 + 1]
        sample = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(sample, 5), _follow(original, 5))
        self.assertEqual(sample["details"][1]["horizons"]["5"]["status"], "unavailable")
        observed = sample["follow_ups"]["5"]["observed"]
        self.assertEqual((observed["groups"], observed["priced"], observed["paired"]), (1, 1, 0))
        del data["bars"][2 * 4]
        sample = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(sample, 5), _follow(original, 5))
        observed = sample["follow_ups"]["5"]["observed"]
        self.assertEqual((observed["groups"], observed["priced"], observed["unavailable"]), (1, 0, 1))

    def test_last_session_event_counts_even_if_it_has_no_start_yet(self):
        data = fixture(count=10)
        _news(data, "first", _stamp(data, 5, micros=-1))
        _news(data, "waiting", _stamp(data, 9, "close", -1))
        _filing(data, _stamp(data, 9, "close"))
        report = _review(data)["available"]
        self.assertEqual(report["filings"]["awaiting_start"], 1)
        self.assertEqual(report["sentiment"]["awaiting_start"], 1)
        last = _follow(report["sentiment"], 5)
        self.assertEqual(last["status"], "observed")
        self.assertEqual((last["filings"], last["sentiment"]), (0, 1))
        expected = datetime.fromisoformat(_stamp(data, 9, "close", -1))
        self.assertEqual(datetime.fromisoformat(last["first_at"]), expected)

    def test_weekend_in_a_multi_session_window_is_inside_the_interval(self):
        data = fixture(count=13)
        _news(data, "friday", _stamp(data, 5, micros=-1))
        _filing(data, "2025-01-11T18:00:00Z")
        sample = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(sample, 1)["status"], "none_observed")
        self.assertEqual(_follow(sample, 3)["filings"], 1)
        self.assertEqual(_follow(sample, 3)["status"], "observed")

    def test_absent_price_alone_keeps_the_single_report_in_its_original_denominator(self):
        data = fixture(count=14)
        _news(data, "first", _stamp(data, 4, micros=-1))
        del data["bars"][2 * 5]
        sample = _review(data)["available"]["sentiment"]
        follow = _follow(sample, 3)
        self.assertEqual(follow["status"], "none_observed")
        self.assertIs(follow["complete"], True)
        subset = sample["follow_ups"]["3"]["single_report"]
        self.assertEqual((subset["groups"], subset["priced"], subset["unavailable"]), (1, 0, 1))
        self.assertIsNone(subset["rise_rate_pct"])
        self.assertIsNone(subset["median_excess_pp"])

    def test_pending_or_invalid_intermediate_session_cannot_establish_an_empty_window(self):
        data = fixture(count=14)
        _news(data, "first", _stamp(data, 4, micros=-1))
        pending = _review(data, end=6)["available"]["sentiment"]
        self.assertEqual(_follow(pending, 3)["status"], "none_observed")
        self.assertIs(_follow(pending, 5)["complete"], False)
        self.assertEqual(_follow(pending, 5)["status"], "uncertain")
        table = pending["follow_ups"]["5"]
        self.assertEqual(table["uncertain"]["pending"], 1)
        self.assertEqual(table["single_report"]["groups"], 0)
        day = data["sessions"][5]
        day.update(calendar_known_at=day["open"], calendar_expires_at=day["close"])
        expired = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(expired, 1)["status"], "none_observed")
        for width in (3, 5):
            result = _follow(expired, width)
            self.assertIs(result["complete"], False)
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(expired["follow_ups"][str(width)]["uncertain"]["unavailable"], 1)

    def test_disputed_later_claim_is_uncertain_unless_a_definite_event_is_present(self):
        data = fixture(count=16)
        _news(data, "first", _stamp(data, 3, micros=-1))
        _news(data, "later", _stamp(data, 4))
        _news(data, "later", _stamp(data, 4), received_at=_stamp(data, 10), score=-.9)
        before = _review(data, end=9)["available"]["sentiment"]
        after = _review(data)["available"]["sentiment"]
        self.assertEqual(_follow(before, 5)["status"], "observed")
        self.assertEqual(_follow(after, 5)["status"], "uncertain")
        self.assertIs(_follow(after, 5)["complete"], False)
        self.assertEqual(after["follow_ups"]["5"]["single_report"]["groups"], 0)
        _filing(data, _stamp(data, 5))
        definite = _follow(_review(data)["available"]["sentiment"], 5)
        self.assertEqual(definite["status"], "observed")
        self.assertEqual(definite["filings"], 1)

    def test_fixed_populations_reconcile_before_detail_limits_and_keep_reports_separate(self):
        data = fixture(count=32)
        for day, key in ((2, "A"), (2, "B"), (9, "C"), (16, "D"), (17, "E"), (31, "F")):
            _news(data, key, _stamp(data, day, micros=-1))
        full = _review(data)
        compact = _review(data, limit=0)
        self.assertEqual(compact["review_id"], full["review_id"])
        for key in ("automatic_promotion", "verified_accuracy", "trading_authority"):
            self.assertIs(full[key], False)
        for clock in ("publication", "available"):
            for kind in ("filings", "sentiment"):
                sample = full[clock][kind]
                self.assertEqual(compact[clock][kind]["details"], [])
                self.assertEqual(compact[clock][kind]["follow_ups"], sample["follow_ups"])
                for width in ("1", "3", "5"):
                    follow = sample["follow_ups"][width]
                    kept = sample["spacing"][width]["kept"]
                    parts = [follow[k] for k in ("none_observed", "observed", "uncertain")]
                    self.assertEqual(sum(part["reports"] for part in parts), kept["reports"])
                    self.assertEqual(sum(part["groups"] for part in parts), kept["groups"])
                    for key in ("priced", "paired", "rose", "beat_benchmark", "pending", "unavailable"):
                        self.assertEqual(sum(part[key] for part in parts), kept["horizons"][width][key])
                        self.assertEqual(follow["all"][key], kept["horizons"][width][key])
        five = full["available"]["sentiment"]["follow_ups"]["5"]
        self.assertEqual((five["none_observed"]["groups"], five["none_observed"]["reports"]), (2, 3))
        self.assertEqual((five["observed"]["groups"], five["uncertain"]["groups"]), (1, 1))
        self.assertEqual(five["single_report"]["groups"], 1)
        self.assertEqual(five["single_report"]["top_paired"]["share_pct"], 100)
        self.assertEqual(five["all"]["leave_one_issuer_out"]["rise_rate_pct"]["undefined"], 1)
        json.dumps(full, allow_nan=False)
