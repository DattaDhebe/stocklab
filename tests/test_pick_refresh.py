"""Publication checks on synthetic, already loaded price and forecast inputs."""

import unittest
from dataclasses import replace
from datetime import date, timedelta
from unittest.mock import patch

from stock_pick_lab import picks
from stock_pick_lab.evidence import Evidence, EvidenceMarket, _Manifest
from stock_pick_lab.history import ForecastHistory, load_forecast_history
from stock_pick_lab.research import Market
from tests import test_history
from tests.test_snapshot_diagnostics import population


def _market(count=2, *, previous=0):
    data = population(count)
    day = date.fromisoformat(data["sessions"][-1 - previous]["date"])
    return Evidence(_Manifest(data), day, None).market()


def _csv():
    source = _market()
    return Market(source.evidence.raw_bars, source.as_of, source.benchmark)


def _withdraw(source, ticker, day, when):
    terms = next(r[2] for r in source.observations if r[2][0].key == ticker and r[2][0].date == day)
    source.observations.append((when, 1, (*terms[:3], True)))


class PickRefreshTests(unittest.TestCase):
    def test_csv_reuse_reports_the_revision_actually_screened(self):
        market = _csv()
        original = market.context()["input_id"]
        key = "XNAS:007.A"
        bars = market.series[key]
        bars[market.as_of] = replace(bars[market.as_of], volume=1)
        revised = market.input_digest(market.as_of)
        self.assertNotEqual(revised, original)
        report = picks.pick_stocks(market, ticker=key)
        self.assertEqual(report["context"]["input_id"], revised)
        self.assertEqual(report["matches"][0]["current"]["levels"]["quantity"], 0)

    def test_same_price_cannot_substitute_a_different_listing_or_session(self):
        ticker = "XNAS:007.A"
        for change in ("listing", "day"):
            market = _csv()
            day = market.as_of
            original = market.series[ticker][day]
            market.series[ticker][day] = (market.series["XNAS:F1"][day] if change == "listing"
                                          else replace(original, date=market.sessions[-2]))
            with self.subTest(change=change), self.assertRaises(ValueError):
                picks.pick_stocks(market, ticker=ticker)

    def test_late_change_after_another_listing_was_sized_invalidates_the_ranked_screen(self):
        levels = picks._levels
        for change in ("csv", "listing", "stock", "benchmark", "actions", "policy"):
            with self.subTest(change=change):
                market = _csv() if change == "csv" else _market()
                day = market.as_of
                selected = []

                def revise(view, row, index, *, selected=selected, market=market, day=day,
                           change=change, **options):
                    result = levels(view, row, index, **options)
                    if view.sessions[index] == day:
                        selected.append(row["ticker"])
                        if len(selected) == 2:
                            if change == "csv":
                                bars = market.series[selected[0]]
                                bars[day] = replace(bars[day], volume=0)
                            elif change == "policy":
                                market.min_turnover = 1e14
                            else:
                                source = market.evidence._source
                                if change == "listing":
                                    listing = source.listings[0]
                                    source.listings[0] = (*listing[:5], False, *listing[6:])
                                elif change == "actions":
                                    source.calendar[day] = replace(source.calendar[day], reviewed=None)
                                else:
                                    key = selected[0] if change == "stock" else market.benchmark
                                    _withdraw(source, key, day, market.evidence.cutoff)
                    return result

                with patch.object(picks, "_levels", revise), self.assertRaises(ValueError):
                    picks.pick_stocks(market)
                self.assertEqual(len(selected), 2)
                if change in ("stock", "listing"):
                    fresh = picks.pick_stocks(market)
                    self.assertEqual([r["ticker"] for r in fresh["matches"]], selected[1:])
                    excluded, = picks.pick_stocks(market, ticker=selected[0])["matches"]
                    self.assertEqual(excluded["current"]["screen_status"], "NO_TRADE")
                    self.assertIsNone(excluded["current"]["levels"])

    def test_a_transient_change_seen_by_the_previous_view_cannot_be_hidden_by_restoration(self):
        market = _market()
        rows = market.evidence._source.listings
        first = rows[0]
        view = picks._view

        def different(snapshot, index, *args):
            if index == len(snapshot.sessions) - 2:
                rows[0] = (*first[:5], False, *first[6:])
                try:
                    return view(snapshot, index, *args)
                finally:
                    rows[0] = first
            return view(snapshot, index, *args)

        with patch.object(picks, "_view", different), self.assertRaises(ValueError):
            picks.pick_stocks(market)
        self.assertEqual(picks.pick_stocks(market)["matched"], 2)

    def test_planning_deadline_changes_after_grading_cannot_publish_stale_calls(self):
        case = test_history.HistoryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.reserve(253, .72)
        market = case.view(253)
        history = load_forecast_history(market, case.book, case.study)
        options = {"history": history, "call_filter": "called"}
        self.assertEqual(picks.pick_stocks(market, **options)["matched"], 1)
        calendar = market.evidence._source.calendar
        later = case.days[254]
        original = ForecastHistory._track_record

        def change(book, view, ticker):
            result = original(book, view, ticker)
            session = calendar[later]
            calendar[later] = replace(session, opening=session.opening + timedelta(seconds=1))
            return result

        with patch.object(ForecastHistory, "_track_record", change), self.assertRaises(ValueError):
            picks.pick_stocks(market, **options)

    def test_future_receipt_is_invisible_and_refresh_work_is_bounded_per_date(self):
        market = _market(8, previous=1)
        expected = picks.pick_stocks(market, limit=8)
        self.assertEqual(expected["matched"], 8)
        source = market.evidence._source
        levels, candidates = picks._levels, EvidenceMarket.candidates
        calls = []

        def append(view, row, index, **options):
            if not any(rev for _, rev, _ in source.observations):
                _withdraw(source, row["ticker"], market.as_of, market.evidence.cutoff + timedelta(microseconds=1))
            return levels(view, row, index, **options)

        def count(view, index):
            calls.append(index)
            return candidates(view, index)

        with patch.object(picks, "_levels", append), patch.object(EvidenceMarket, "candidates", count):
            self.assertEqual(picks.pick_stocks(market, limit=8), expected)
        self.assertLessEqual(len(calls), 4)
