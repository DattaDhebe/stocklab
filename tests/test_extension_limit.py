"""An optional daily price ceiling must not depend on floating-point ties."""

import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Inexact, localcontext
from math import inf, nextafter
from unittest.mock import patch

from stock_pick_lab import picks
from stock_pick_lab.data import Bar
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.pick_dashboard import _page
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.research import Market
from tests.test_evidence import fixture


def series(name, last, first=100, *, days=202):
    start = date(2024, 1, 1)
    for i in range(-days, 0):
        close = last if i == -1 else first if i == -21 else 100 if i >= -50 else 95
        # Eleven unit ranges and two flat bars precede a three-unit move.
        high = last if i == -1 else close + int(-14 <= i <= -4)
        low = 100 if i == -1 else close
        yield Bar(start + timedelta(days=days+i), "XNAS", name, low, high, low, close, 20000)


def market(*rows):
    bars = [bar for args in rows for bar in series(*args)]
    return Market(bars, bars[-1].date, None)


class ExtensionTest(unittest.TestCase):
    def test_recheck_catches_repeatable_errors_on_both_sides_of_a_tie(self):
        compute = picks._extension
        for first, fault in ((100, False), (nextafter(100, 0), True), (100, 1)):
            tape = market(("ONE", 103, first))

            def wrong(window, last=tape.as_of, value=fault):
                record = compute(window)
                if window[-1].date == last:
                    record["within_limit"] = value
                return record

            with (self.subTest(first=first, fault=fault), patch.object(picks, "_extension", wrong),
                  self.assertRaisesRegex(ValueError, "extension")):
                pick_stocks(tape, limit_extension=True)

    def test_recheck_checks_earlier_window_and_hidden_exclusions(self):
        tape = market(("KEEP", 103), ("SKIP", 104))
        compute = picks._extension
        for symbol, offset, field in (("KEEP", -2, "maximum_close"), ("KEEP", -1, "prior_mean_20"),
                                      ("SKIP", -1, "atr_14"), ("SKIP", -1, "maximum_close")):
            def shifted(window, name=symbol, day=tape.sessions[offset], key=field):
                record = compute(window)
                if window[-1].symbol == name and window[-1].date == day:
                    record[key] = nextafter(record[key], 0)
                return record

            with (self.subTest(symbol=symbol, field=field), patch.object(picks, "_extension", shifted),
                  self.assertRaisesRegex(ValueError, "extension")):
                pick_stocks(tape, limit=1, limit_extension=True)

    def test_last_overnight_gap_is_part_of_the_fourteenth_range(self):
        bars = list(series("GAP", 103))
        bars[-1] = replace(bars[-1], open=103, low=103)
        tape = Market(bars, bars[-1].date)
        item, = pick_stocks(tape, limit_extension=True)["matches"]
        self.assertEqual(item["current"]["extension"]["atr_14"], 1)

        def intraday_only(window):
            return [(b.high, b.low) for b in window[-14:]]

        with patch.object(picks, "_range_bounds", intraday_only), self.assertRaisesRegex(ValueError, "extension"):
            pick_stocks(tape, limit_extension=True)

    def test_check_retains_the_signal_time_split_and_disclosure(self):
        data = fixture(count=202)
        earlier, latest = data["sessions"][-2:]
        ticker = "XNAS:007.A"
        for row, bar in zip(data["bars"][::2], series("007.A", 103), strict=True):
            scale = 2 if row["date"] != latest["date"] else 1
            row.update({k: scale * getattr(bar, k) for k in ("open", "high", "low", "close")})
        data["actions"] = [{"ticker": ticker, "issuer": "CITY", "kind": "split", "numerator": 2,
                            "denominator": 1, "known_at": earlier["decision"], "ex_date": latest["date"]}]
        data["sentiment"] = [{"ticker": ticker, "issuer": "CITY", "id": "late", "score": -1,
                              "published_at": earlier["open"], "received_at": latest["close"]}]
        tape = Evidence(_Manifest(data), date.fromisoformat(latest["date"]), None).market()
        item, = pick_stocks(tape, ticker=ticker, updated="news", basis="reports", limit_extension=True)["matches"]
        self.assertTrue(item["news_updated"])
        self.assertIsNone(item["previous"]["reports"]["news"])
        self.assertEqual(item["previous"]["extension"]["prior_mean_20"], 200)
        self.assertEqual(item["current"]["extension"]["maximum_close"], 103)
        self.assertEqual(item["current"]["direction"], "fall")

    def test_report_checks_returned_evidence_and_exclusion_examples(self):
        tape = market(("KEEP", 103), ("REJECT", 104))
        filter_rows = picks._filter_extension
        for defect in ("answer", "flag", "example", "reason", "omitted", "count", "lost_prior"):
            def change(matches, error=defect):
                shown, audit = filter_rows(matches)
                if error in ("answer", "flag"):
                    current = shown[0]["current"]
                    current["extension"] = dict(current["extension"], within_limit=False if error == "answer" else 1)
                elif error == "example":
                    audit["examples"][0]["maximum_close"] = 0
                elif error == "reason":
                    audit["examples"][0]["within_limit"] = 0
                elif error == "omitted":
                    shown.clear()
                elif error == "lost_prior":
                    shown[0]["previous"] = None
                else:
                    audit["excluded"] = 0
                return shown, audit

            with (self.subTest(defect=defect), patch.object(picks, "_filter_extension", change),
                  self.assertRaisesRegex(ValueError, "extension")):
                pick_stocks(tape, limit_extension=True)

    def test_missing_evidence_cannot_look_like_an_above_limit_rejection(self):
        tape = market(("DROP", 104))
        with patch.object(picks, "_extension", return_value=None):
            self.assertEqual(pick_stocks(tape)["matched"], 1)
            with self.assertRaisesRegex(ValueError, "extension"):
                pick_stocks(tape, limit_extension=True)

    def test_exact_tie_and_prior_close_one_step_either_side(self):
        for first, accepted in ((100, True), (nextafter(100, inf), True), (nextafter(100, 0), False)):
            with self.subTest(first=first), localcontext() as context:
                context.prec = 4
                context.traps[Inexact] = True
                tape = market(("ONE", 103, first))
                baseline = pick_stocks(tape)
                result = pick_stocks(tape, limit_extension=True)
                self.assertEqual(baseline, pick_stocks(tape, limit_extension=False))
                self.assertNotIn("extension_checks", baseline)
                self.assertEqual(baseline["matches"][0]["current"]["screen_status"], "WATCH")
                self.assertEqual(result["matched"], int(accepted))
                check = (result["matches"][0]["current"]["extension"] if accepted
                         else result["extension_checks"]["examples"][0])
                self.assertEqual(check["within_limit"], accepted)
                self.assertEqual(check["maximum_close"], 103 if accepted else nextafter(103, 0))
                self.assertFalse(result["verified_accuracy"])

    def test_signal_close_enters_range_but_not_the_prior_mean(self):
        result = pick_stocks(market(("ONE", 103), ("TWO", 104)), limit_extension=True)
        checks = result["extension_checks"]
        self.assertEqual((checks["examined"], checks["excluded"]), (2, 1))
        self.assertEqual(checks["reasons"], {"above_limit": 1})
        self.assertEqual(checks["examples"][0]["ticker"], "XNAS:TWO")
        self.assertAlmostEqual(checks["examples"][0]["maximum_close"], 100 + 3 * 15 / 14)
        self.assertEqual(result["entry_checks"]["examined"], 1)
        item, = result["matches"]
        self.assertEqual(item["current"]["extension"]["maximum_close"], 103)
        self.assertLess(item["previous"]["extension"]["maximum_close"], 103)

    def test_exclusions_precede_slot_allocation_and_keep_denominators(self):
        tape = market(("KEEP", 103), *((f"SKIP{i}", 104) for i in range(7)))
        before = pick_stocks(tape, limit=1)
        result = pick_stocks(tape, limit=1, limit_extension=True, affordable_first=True)
        self.assertEqual(result["direction_counts"], before["direction_counts"])
        self.assertEqual(result["extension_checks"]["excluded"], 7)
        self.assertEqual(len(result["extension_checks"]["examples"]), 5)
        self.assertEqual(result["affordability"]["reviewed"], 1)
        self.assertEqual(result["matches"][0]["ticker"], "XNAS:KEEP")

    def test_short_history_is_unavailable_and_flag_is_strict(self):
        bars = list(series("SHORT", 103, days=17))
        tape = Market(bars, bars[-1].date, None)
        with self.assertRaisesRegex(ValueError, "limit_extension"):
            pick_stocks(tape, limit_extension=1)
        result = pick_stocks(tape, ticker="XNAS:SHORT", limit_extension=True)
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["extension_checks"]["reasons"], {"unavailable": 1})

    def test_dashboard_distinguishes_a_rounded_tie_and_checks_totals(self):
        tape = market(("ONE", 103), ("TWO", 103, nextafter(100, 0)))
        result = pick_stocks(tape, limit_extension=True, affordable_first=True)
        page = _page(result)
        self.assertIn("1 of 2 excluded", page)
        self.assertIn("103 &gt; 102.99999999999999", page)
        result["extension_checks"]["excluded"] = 0
        with self.assertRaisesRegex(ValueError, "extension review"):
            _page(result)
