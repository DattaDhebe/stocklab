"""Fictional session evidence can fail long after an independent exit."""

import unittest
from collections import deque
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab.horizon_coverage import coverage, session_coverage, window_views
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.sale_integrity import check_incomplete
from tests.test_horizon_sale import bar, history, inputs
from tests.test_training_identity import cohort


class HorizonSessionGapsTests(unittest.TestCase):
    def test_invalid_prices_never_manufacture_a_fill_or_trigger(self):
        for length in (15, 90):
            for index, fields in ((0, {"open": True}), (0, {"close": float("nan")}),
                                  (1, {"low": -1}), (1, {"high": 1e13}), (2, {"close": 120}),
                                  (-1, {"close": 0}), (-1, {"low": None})):
                args = inputs(history(length))
                view, row, signal, dates = args[:4]
                day = dates[index]
                series = view.series[row["ticker"]]
                series[day] = replace(series[day], **fields)
                with self.subTest(length=length, day=day, fields=fields):
                    self.assertEqual(coverage(view, row, signal, dates),
                                     {"complete": False, "first_gap": day.isoformat(), "reason": "invalid_ohlc"})
                    sale = replay_sale(*args)
                    self.assertEqual((sale["status"], sale["reason"]), ("unresolved", "invalid_ohlc"))
                    self.assertEqual(sale["entry"] is None, index == 0)
                    self.assertIsNone(sale["net_return"])
                    check_incomplete(sale)

    def test_valid_opening_refusal_precedes_invalid_intraday_range(self):
        args = inputs(history())
        view, row, signal, dates = args[:4]
        series = view.series[row["ticker"]]
        series[dates[0]] = replace(series[dates[0]], open=102, high=None)
        result = replay_sale(*args)
        self.assertEqual((result["status"], result["reason"]), ("unfilled", "open_gap"))
        self.assertEqual(coverage(view, row, signal, dates)["reason"], "invalid_ohlc")

    def test_a_receipt_must_exist_between_the_session_close_and_the_view_cutoff(self):
        args = inputs(history())
        view, row, signal, dates = args[:4]
        day = dates[1]
        receipts = view.evidence.received[row["ticker"]]
        closing = view.evidence._source.calendar[day].close
        cutoff = view.evidence.cutoff
        for stamp, reason in ((None, "missing_price_receipt"), (closing.replace(tzinfo=None), "invalid_price_receipt"),
                              (closing - timedelta(microseconds=1), "invalid_price_receipt"),
                              (cutoff + timedelta(microseconds=1), "late_price_receipt")):
            with self.subTest(stamp=stamp):
                if stamp is None:
                    del receipts[day]
                else:
                    receipts[day] = stamp
                self.assertEqual(coverage(view, row, signal, dates),
                                 {"complete": False, "first_gap": day.isoformat(), "reason": reason})
                self.assertEqual(replay_sale(*args)["status"], "unresolved")
        for stamp in (closing, cutoff):
            receipts[day] = stamp
            self.assertTrue(coverage(view, row, signal, dates)["complete"])

    def test_all_failures_after_a_stop_are_dated_and_counted_once_per_offer_session(self):
        def damaged(*args):
            dates, original, latest = window_views(*args)
            series = original.series[ticker]
            del series[dates[2]]
            series[dates[4]] = replace(series[dates[4]], low=-1, volume=True)
            del original.evidence.received[ticker][dates[6]]
            series[dates[-1]] = replace(series[dates[-1]], volume=1.25)
            return dates, original, latest

        for length in (15, 90):
            data = history(length)
            ticker = data["listings"][0]["ticker"]
            bar(data, 1, low=95)
            audit, record, _, dates = cohort(data)
            with patch("stock_pick_lab.horizon_replay.window_views", damaged):
                record()
            report = audit.report()
            item, = report["details"]
            with self.subTest(length=length):
                self.assertEqual(item["ticker"], ticker)
                self.assertEqual(item["original"]["normal"]["reason"], "stop")
                self.assertEqual(item["original"]["coverage"]["first_gap"], dates[2].isoformat())
                self.assertEqual(item["original"]["session_gaps"], [
                    {"date": dates[2].isoformat(), "reasons": ["missing_session"]},
                    {"date": dates[4].isoformat(), "reasons": ["invalid_ohlc", "invalid_volume"]},
                    {"date": dates[6].isoformat(), "reasons": ["missing_price_receipt"]},
                    {"date": dates[-1].isoformat(), "reasons": ["invalid_volume"]},
                ])
                self.assertEqual(item["latest"]["session_gaps"], [])
                self.assertEqual(report["coverage_gained"], 1)
                for block in (report, report["first_per_issuer"]):
                    self.assertEqual(block["original"]["gap_reasons"], {"missing_session": 1})
                    self.assertEqual(block["original"]["gap_sessions"], 4)
                    self.assertEqual(block["original"]["session_gap_reasons"], {
                        "missing_session": 1, "invalid_ohlc": 1, "invalid_volume": 2, "missing_price_receipt": 1})
                    self.assertEqual(block["original"]["normal"]["excluded_completed"], 1)
                    self.assertEqual(block["latest"]["gap_sessions"], 0)
                audit.begin(dates[-1] + timedelta(days=1))
                self.assertEqual(audit.walk.fit.sales, 0)

    def test_later_gaps_remain_in_the_digest_when_detail_is_omitted(self):
        results = []
        for day in (5, 9):
            data = history()
            bar(data, 1, low=95)
            del data["bars"][2 * (199 + day)]
            del data["bars"][2 * (199 + 2)]
            audit, record, _, _ = cohort(data)
            audit.details = deque(maxlen=0)
            record()
            report = audit.report()
            self.assertEqual(report["details"], [])
            self.assertEqual(report["details_omitted"], 1)
            self.assertEqual(report["original"]["session_gap_reasons"], {"missing_session": 2})
            results.append(report["detail_digest"])
        self.assertNotEqual(*results)

    def test_calendar_action_and_price_gaps_share_one_date_and_preserve_identity(self):
        data = history()
        session = data["sessions"][202]
        session.update(calendar_known_at=session["close"], calendar_expires_at=data["sessions"][203]["open"])
        del session["actions_reviewed_at"]
        view, row, signal, dates = inputs(data)[:4]
        del view.evidence.received[row["ticker"]][dates[2]]
        first, gaps = session_coverage(view, row, signal, dates)
        self.assertEqual(first, coverage(view, row, signal, dates))
        self.assertEqual(first["reason"], "calendar_unavailable")
        self.assertEqual(gaps, [{"date": session["date"], "reasons": [
            "calendar_unavailable", "actions_unknown", "missing_price_receipt"]}])
        # A different issuer cannot inherit the first company's damaged quote.
        _, foreign = session_coverage(view, dict(row, issuer="OTHER"), signal, dates)
        self.assertEqual(foreign, [{"date": day.isoformat(), "reasons": ["issuer_changed"]} for day in dates])
