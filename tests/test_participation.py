"""Fictional daily breadth with a separate point-in-time listing universe."""

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from unittest.mock import patch

from stock_pick_lab.demo import participation_panel as panel_for
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_evidence import fixture


def market_for(data):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()


def measure(market, panel, indices=(25,)):
    from stock_pick_lab.participation import participation
    return participation(market, panel, indices)


class ParticipationTests(unittest.TestCase):
    def setUp(self):
        self.market = market_for(fixture(count=27))
        self.data = panel_for(self.market)

    def test_exact_gap_equal_date_weight_overlap_and_no_historical_reprojection(self):
        panel = market_for(self.data)
        with patch.object(Evidence, "__init__", side_effect=AssertionError("reconstructed signal")), localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            values, report = measure(self.market, panel, iter([25, 26]))
        self.assertEqual(values, {25: Decimal("1.25"), 26: Decimal("1.25")})
        self.assertEqual((report["signal_dates"], report["covered_dates"]), (2, 26))
        self.assertEqual(len(report["signals"]), 2)
        self.assertEqual(report["observations"][0]["above_open"], 25)
        self.assertEqual(report["signals"][0]["as_of"], str(self.market.sessions[24]))
        self.assertEqual(report["signals"][0]["gap_pp"], 12.5)
        self.assertFalse(report["verified_accuracy"])
        self.assertEqual(len(report["digest"]), 64)
        json.dumps(report, allow_nan=False)

    def test_day_weight_and_clipping_in_both_directions(self):
        data = panel_for(self.market, 200)
        for n, row in enumerate(data["bars"]):
            day, member = divmod(n, 200)
            row.update(close=100 + int(member < (100 if day >= 20 else 40)),
                       volume=0 if day < 20 and member >= 100 else 1000)
        self.assertEqual(measure(self.market, market_for(data))[0][25], Decimal(1))
        for sign in (-1, 1):
            for n, row in enumerate(data["bars"]):
                row["close"] = 100 + (sign if n // 200 >= 20 else -sign)
            value, report = measure(self.market, market_for(data))
            self.assertEqual(value[25], 4 * sign)
            self.assertEqual(report["signals"][0]["gap_pp"], 100 * sign)

    def test_unavailable_receipts_future_claims_and_signal_day_have_no_influence(self):
        first = measure(self.market, market_for(self.data))
        self.data["bars"].append(dict(self.data["bars"][0], revision=1, close=99,
                                      received_at=self.data["sessions"][1]["open"]))
        self.data["bars"][-2]["volume"] = 2**53
        self.data["bars"][2500]["close"] = 99
        self.data["bars"].reverse()
        self.assertEqual(measure(self.market, market_for(self.data)), first)
        self.data["bars"][0]["received_at"] = self.data["sessions"][0]["decision"]
        with self.assertRaisesRegex(ValueError, "100"):
            measure(self.market, market_for(self.data))

    def test_drop_all_duplicates_ambiguous_zero_withdrawn_missing_and_mismatched(self):
        data = panel_for(self.market, 107)
        rows = data["bars"]
        rows.append(dict(rows[0]))
        data["listings"].append(dict(data["listings"][1]))
        rows[2]["volume"] = 0
        rows[3]["withdrawn"] = True
        rows[4]["issuer"] = "OTHER"
        data["listings"][5]["eligible"] = False
        rows[6]["received_at"] = data["sessions"][1]["open"]
        _, report = measure(self.market, market_for(data))
        first = report["observations"][0]
        self.assertEqual((first["population"], first["measured"], first["above_open"]), (107, 100, 18))
        self.assertEqual(sum(first["excluded"].values()), 7)
        self.assertEqual(first["excluded"]["duplicate_symbol"], 1)

    def test_bad_raw_values_rejected_even_if_the_row_would_be_excluded(self):
        data = panel_for(self.market, 101)
        data["bars"].append(dict(data["bars"][0]))
        panel = market_for(data)
        source = panel.evidence._source
        when, revision, (bar, *other) = source.observations[-1]
        for fields in ({"volume": 2**53}, {"volume": -1}, {"volume": True}, {"volume": 0.25},
                       {"high": 80}, {"open": 0}, {"close": float("nan")}):
            source.observations[-1] = when, revision, (replace(bar, **fields), *other)
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "raw"):
                measure(self.market, panel)
        source.observations[-1] = when, revision, (replace(bar, volume=2**53 - 1), *other)
        self.assertEqual(measure(self.market, panel)[1]["observations"][0]["measured"], 100)

    def test_provider_dispute_excludes_an_otherwise_valid_singleton(self):
        data = panel_for(self.market, 101)
        before = measure(self.market, market_for(data))
        data["bars"][0]["disputed"] = False
        self.assertEqual(measure(self.market, market_for(data)), before)
        data["bars"][0]["disputed"] = True
        changed = measure(self.market, market_for(data))[1]["observations"][0]
        self.assertEqual(changed["measured"], 100)
        self.assertEqual(changed["excluded"]["unresolved_observation"], 1)
        self.assertNotEqual(changed["observations_digest"], before[1]["observations"][0]["observations_digest"])

    def test_changed_counts_and_identical_direction_substitution_both_change_identity(self):
        first = measure(self.market, market_for(self.data))
        self.data["bars"][0]["close"] = 102
        second = measure(self.market, market_for(self.data))
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1]["digest"], second[1]["digest"])
        self.data["listings"][0]["issuer"] = "REPLACEMENT"
        for row in self.data["bars"][::100]:
            row["issuer"] = "REPLACEMENT"
        third = measure(self.market, market_for(self.data))
        self.assertEqual(second[0], third[0])
        self.assertNotEqual(second[1]["universe_digest"], third[1]["universe_digest"])

    def test_calendar_mismatch_extra_or_missing_session_and_thin_dates_fail_closed(self):
        for change in ("id", "clock", "missing", "extra", "thin", "expiry"):
            data = panel_for(self.market)
            session = data["sessions"][10]
            if change == "id":
                data["calendar_id"] = "other"
            elif change == "clock":
                decision = self.market.evidence._source.calendar[self.market.sessions[10]].decision
                session["decision"] = (decision + timedelta(seconds=1)).isoformat()
            elif change == "missing":
                data["sessions"].remove(session)
                data["bars"] = [r for r in data["bars"] if r["date"] != session["date"]]
            elif change == "extra":
                day = self.market.sessions[5]
                extra = day + timedelta(days=1)
                self.assertNotIn(extra, self.market.sessions)
                data["sessions"].insert(6, {k: v.replace(str(day), str(extra))
                                            for k, v in data["sessions"][5].items()})
            elif change == "thin":
                data["bars"][1000]["volume"] = 0
            else:
                session.update(calendar_known_at=session["open"], calendar_expires_at=session["decision"])
            panel = market_for(data)
            with self.subTest(change=change), self.assertRaises(ValueError):
                measure(self.market, panel)

    def test_only_preceding_dates_are_required_and_the_cutoff_is_inclusive(self):
        baseline = measure(self.market, market_for(self.data))
        prior = self.data["sessions"][24]
        self.data["bars"][2400]["received_at"] = prior["decision"]
        self.data["sessions"] = self.data["sessions"][:25]
        self.data["bars"] = self.data["bars"][:2500]
        current = measure(self.market, market_for(self.data))
        self.assertEqual(current[0], baseline[0])
        self.assertNotEqual(current[1]["digest"], baseline[1]["digest"])
        deadline = self.market.evidence._source.calendar[self.market.sessions[24]].decision
        self.data["bars"][2400]["received_at"] = (deadline + timedelta(microseconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "100"):
            measure(self.market, market_for(self.data))

    def test_membership_is_local_to_each_session_and_late_changes_are_ignored(self):
        old = measure(self.market, market_for(self.data))
        row = self.data["listings"][0]
        self.data["listings"].append(dict(row, known_at=self.data["sessions"][25]["open"], issuer="OTHER"))
        self.assertEqual(measure(self.market, market_for(self.data)), old)
        self.data["listings"][-1]["known_at"] = self.data["sessions"][24]["decision"]
        with self.assertRaisesRegex(ValueError, str(self.market.sessions[24])):
            measure(self.market, market_for(self.data))

    def test_venue_and_index_validation_and_empty_schedule(self):
        panel = market_for(self.data)
        for indices in ([24], [25, 25], [26, 25], [27], [True], None):
            with self.subTest(indices=indices), self.assertRaises(ValueError):
                measure(self.market, panel, indices)
        values, report = measure(self.market, panel, [])
        self.assertEqual(values, {})
        self.assertEqual(report["signal_dates"], 0)
        other = market_for(fixture("XTKS", "Asia/Tokyo", "JPY", count=27))
        with self.assertRaises(ValueError):
            measure(other, panel)
