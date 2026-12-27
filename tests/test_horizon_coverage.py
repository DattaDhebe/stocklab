"""Full-window price coverage on fictional historical evidence."""

import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

from stock_pick_lab.economics import _fill, _size, _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_coverage import coverage, window_views
from tests.test_evidence import fixture

ROW = {"ticker": "XNAS:007.A", "issuer": "CITY"}
FULL = {"complete": True, "first_gap": None, "reason": None}


def market(data, cutoff=None):
    end = date.fromisoformat(data["sessions"][-1]["date"])
    return Evidence(_Manifest(data), end, cutoff).market(min_turnover=1000, selector="full")


def reports(data, horizon=15, *, cutoff=None):
    tape = market(data, cutoff)
    period, old, latest = window_views(tape, 0, horizon)
    return tuple(coverage(view, ROW, tape.sessions[0], period) for view in (old, latest))


def gap(data, index, reason):
    return {"complete": False, "first_gap": data["sessions"][index]["date"], "reason": reason}


class HorizonCoverageTests(unittest.TestCase):
    def test_required_length_and_scheduled_terminal_decision(self):
        for horizon in (15, 90):
            data = fixture(count=horizon + 1)
            stamp = datetime.fromisoformat(data["sessions"][-1]["decision"])
            with self.subTest(horizon=horizon), self.assertRaisesRegex(ValueError, "pending"):
                window_views(market(data, stamp - timedelta(microseconds=1)), 0, horizon)
            tape = market(data, stamp)
            period, original, latest = window_views(tape, 0, horizon)
            self.assertEqual(period, tuple(tape.sessions[1:]))
            self.assertEqual(original.evidence.cutoff, stamp)
            self.assertEqual((original.selector, original.min_turnover), ("full", 1000))
            self.assertEqual(coverage(latest, ROW, tape.sessions[0], period), FULL)
            with self.assertRaisesRegex(ValueError, "pending"):
                window_views(tape, 1, horizon)
        for index, span in ((-1, 15), (True, 15), (91, 15), (0, 15.), (0, 5), (0, 89)):
            with self.subTest(index=index, span=span), self.assertRaises(ValueError):
                window_views(tape, index, span)
        with self.assertRaises(ValueError):
            window_views(tape.evidence, 0, 15)

    def test_first_day_stop_never_shortens_observation_period(self):
        for horizon in (15, 90):
            data = fixture(count=200 + horizon)
            data["bars"][400]["low"] = 104.
            del data["bars"][2 * (198 + horizon)]
            tape = market(data).evidence.market()
            row, = tape.candidates(199)
            signal = tape.sessions[199]
            period, original, latest = window_views(tape, 199, horizon)
            terms = _terms(tape, None, 100000.)
            plan = _size(tape, row, signal, terms, Decimal(100000))
            fill = _fill(tape, plan, signal, period, terms)
            self.assertEqual((fill.status, fill.reason, fill.day), ("completed", "stop", period[0]))
            for view in (original, latest):
                with self.subTest(horizon=horizon, date=view.as_of):
                    self.assertEqual(coverage(view, row, signal, period),
                                     gap(data, 198 + horizon, "missing_session"))

    def test_post_decision_revision_and_withdrawal_are_distinct_claims(self):
        data = fixture(count=16)
        when = datetime.fromisoformat(data["sessions"][-1]["decision"]) + timedelta(microseconds=1)
        bar = data["bars"][14]
        revised = dict(bar, revision=1, received_at=when.isoformat(), high=bar["high"] + 1)
        data["bars"].append(revised)
        period, old, latest = window_views(market(data, when), 0, 15)
        self.assertEqual(old.series[ROW["ticker"]][period[6]].high, bar["high"])
        self.assertEqual(latest.series[ROW["ticker"]][period[6]].high, revised["high"])
        self.assertEqual(reports(data, cutoff=when), (FULL, FULL))
        revised["withdrawn"] = True
        self.assertEqual(reports(data, cutoff=when), (FULL, gap(data, 7, "missing_session")))
        revised.update(revision=0, withdrawn=False)
        self.assertEqual(reports(data, cutoff=when), (FULL, gap(data, 7, "missing_session")))

    def test_late_bar_and_inventory_do_not_rewrite_original_coverage(self):
        for horizon in (15, 90):
            data = fixture(count=horizon + 2)
            sessions = data["sessions"]
            data["bars"][2]["received_at"] = sessions[-1]["open"]
            sessions[4]["actions_reviewed_at"] = sessions[-1]["open"]
            self.assertEqual(reports(data, horizon), (gap(data, 1, "missing_session"), FULL))
            data["bars"][2]["received_at"] = sessions[horizon]["decision"]
            self.assertEqual(reports(data, horizon), (gap(data, 4, "actions_unknown"), FULL))

    def test_observed_zero_volume_and_dividend_without_cash_receipt(self):
        data = fixture(count=16)
        sessions = data["sessions"]
        data["bars"][2]["volume"] = 0
        data["actions"] = [dict(ROW, kind="dividend", amount=.5, ex_date=sessions[15]["date"],
                                known_at=sessions[14]["close"])]
        self.assertEqual(reports(data), (FULL, FULL))
        data["actions"][0]["known_at"] = sessions[15]["open"]
        self.assertEqual(reports(data), (gap(data, 15, "action_timing"),) * 2)

    def test_unusable_dividend_reference_is_not_a_missing_cash_receipt(self):
        data = fixture(count=17)
        sessions = data["sessions"]
        action = dict(ROW, kind="dividend", amount=200., ex_date=sessions[16]["date"],
                      known_at=sessions[12]["close"])
        data["actions"] = [action]
        self.assertEqual(reports(data), (FULL, FULL))
        action["ex_date"] = sessions[15]["date"]
        self.assertEqual(reports(data), (gap(data, 15, "actions_unknown"),) * 2)

    def test_session_calendar_inventory_and_action_identity(self):
        data = fixture(count=16)
        sessions = data["sessions"]
        action = dict(ROW, kind="split", numerator=2, denominator=1, known_at=sessions[6]["decision"],
                      ex_date=sessions[7]["date"])
        data["actions"] = [action]
        self.assertEqual(reports(data), (FULL, FULL))
        action["issuer"] = "OTHER"
        self.assertEqual(reports(data), (gap(data, 7, "actions_unknown"),) * 2)
        action.update(issuer="CITY", known_at=sessions[7]["decision"])
        self.assertEqual(reports(data), (gap(data, 7, "actions_unknown"),) * 2)
        del sessions[5]["actions_reviewed_at"]
        self.assertEqual(reports(data), (gap(data, 5, "actions_unknown"),) * 2)
        sessions[2].update(calendar_known_at=sessions[2]["close"], calendar_expires_at=sessions[3]["open"])
        self.assertEqual(reports(data), (gap(data, 2, "calendar_unavailable"),) * 2)

    def test_later_ticker_reassignment_only_matters_if_it_intersects_the_window(self):
        data = fixture(count=17)
        sessions = data["sessions"]
        listing = data["listings"][0]
        listing["through"] = sessions[15]["date"]
        self.assertEqual(reports(data), (FULL, FULL))
        new = {**listing, "issuer": "OTHER", "from": sessions[16]["date"],
               "through": sessions[16]["date"], "known_at": sessions[16]["open"]}
        data["listings"].append(new)
        data["bars"][-2]["issuer"] = "OTHER"
        self.assertEqual(reports(data), (FULL, FULL))
        new["from"] = sessions[15]["date"]
        self.assertEqual(reports(data), (FULL, gap(data, 1, "ambiguous_listing")))
        data["listings"].pop()
        listing["through"] = sessions[12]["date"]
        self.assertEqual(reports(data), (gap(data, 13, "listing_ineligible"),) * 2)
        listing["eligible"] = False
        self.assertEqual(reports(data), (gap(data, 1, "listing_ineligible"),) * 2)

    def test_identity_conflict_misplaced_bar_and_noncontiguous_period(self):
        data = fixture(count=17)
        data["bars"][8]["issuer"] = "OTHER"
        self.assertEqual(reports(data), (gap(data, 4, "missing_session"),) * 2)
        tape = market(data)
        period, _, latest = window_views(tape, 0, 15)
        signal = tape.sessions[0]
        self.assertEqual(coverage(latest, dict(ROW, issuer="OTHER"), signal, period),
                         gap(data, 1, "issuer_changed"))
        series = latest.series[ROW["ticker"]]
        series[period[1]] = series[period[0]]
        self.assertEqual(coverage(latest, ROW, signal, period), gap(data, 2, "missing_session"))
        for invalid in ((), period[:-1], tape.sessions[2:], period[:-1] + period[:1]):
            with self.assertRaises(ValueError):
                coverage(latest, ROW, signal, invalid)
