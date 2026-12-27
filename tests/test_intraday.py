"""Fictional minute histories with independently calculated levels."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, localcontext

from stock_pick_lab.intraday import audit_intraday, demo_intraday


def stamp(value, **delta):
    return (datetime.fromisoformat(value).astimezone(UTC) + timedelta(**delta)).isoformat()


def record(label, stop, target, attempted=True):
    return {"attempted": attempted, "label": label, "stop": stop, "target": target}


def signal(data, **prices):
    for row in data["minutes"][-5:]:
        row.update(prices)


class IntradayTests(unittest.TestCase):
    def test_international_round_trip_with_exact_turnover_and_volume_boundaries(self):
        for venue, currency in (("us", "USD"), ("india", "INR"), ("japan", "JPY"), ("uk", "GBP")):
            with self.subTest(venue=venue):
                data = demo_intraday(venue)
                data["minimum_turnover"] = 51000
                before = deepcopy(data)
                report = audit_intraday(data)
                self.assertEqual(data, before)
                self.assertEqual(audit_intraday(json.loads(json.dumps(data))), report)
                json.dumps(report, allow_nan=False)
                self.assertTrue(report["matched"] and report["attempted"] and report["synthetic"])
                self.assertFalse(report["verified_accuracy"] or report["verified_execution"])
                self.assertEqual((report["currency"], report["minutes_used"]), (currency, 105))
                self.assertEqual((report["label"], report["stop"], report["target"]), ("breakout", 98, 110))
                self.assertEqual(report["metrics"]["relative_volume"], 1)
                self.assertEqual(report["metrics"]["turnover"], 51000)
                self.assertEqual(report["metrics"]["atr_14"], 2)
                self.assertEqual(report["metrics"]["stop_distance"], 4)
        with self.assertRaises(ValueError):
            demo_intraday("unknown")

    def test_reversal_precedes_breakout_and_refusals_need_matching_levels(self):
        data = demo_intraday("india")
        signal(data, low=98)
        data["record"] = record("reversal", 97.46428571, 111.07142857, False)
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 3, ROUND_DOWN
            result = audit_intraday(data)
        self.assertTrue(result["eligible"])
        self.assertFalse(result["attempted"])
        self.assertAlmostEqual(result["metrics"]["atr_14"], 15 / 7)
        self.assertAlmostEqual(result["metrics"]["stop_distance"], 127 / 28)
        for change in ({"label": "breakout"}, {"target": 111.07142858}, {"stop": 97.46428572}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit_intraday({**data, "record": {**data["record"], **change}})

    def test_momentum_requires_both_strict_increases_and_prior_mean(self):
        data = demo_intraday("uk")
        data["reward_multiple"] = 1
        data["minutes"][-6]["close"] = 100.25
        signal(data, open=100, high=101, low=99, close=100.5)
        data["record"] = record("momentum", 96.5, 104.5)
        report = audit_intraday(data)
        self.assertEqual(report["metrics"]["prior_mean_close"], 100.0125)
        for previous, first in ((100.5, 100), (100, 100), (100.25, 101)):
            item = deepcopy(data)
            item["minutes"][-6]["close"] = previous
            for index in range(4, 90, 5):
                item["minutes"][index]["close"] = first
            item["record"] = record(None, None, None, False)
            self.assertIn("no_pattern", audit_intraday(item)["reasons"])

    def test_true_range_uses_previous_close_and_only_last_fourteen_blocks(self):
        data = demo_intraday("japan")
        # Outlier is one full block before the ATR window.
        data["minutes"][30]["low"] = 50
        signal(data, open=104, high=104, low=103, close=104)
        data["record"] = record("breakout", 98.46428571, 115.07142857)
        report = audit_intraday(data)
        self.assertAlmostEqual(report["metrics"]["atr_14"], 15 / 7)
        self.assertAlmostEqual(report["metrics"]["stop_distance"], 155 / 28)

    def test_all_setup_gates_apply_before_attempt_or_refusal(self):
        for reason in ("relative_volume", "turnover", "signal_range", "atr_risk", "extended", "stop_risk"):
            with self.subTest(reason=reason):
                data = demo_intraday("us")
                if reason == "relative_volume":
                    data["minutes"][-3]["volume"] -= 1
                elif reason == "turnover":
                    data["minimum_turnover"] = 51000.00000001
                elif reason == "signal_range":
                    signal(data, open=102, high=102, low=102, close=102)
                elif reason == "atr_risk":
                    for row in data["minutes"][:-5]:
                        row["low"] = 96
                elif reason == "extended":
                    signal(data, open=107, high=108, low=107, close=108)
                else:
                    data["minutes"][-6]["low"] = 90
                data["record"] = record(None, None, None)
                with self.assertRaises(ValueError):
                    audit_intraday(data)
                data["record"]["attempted"] = False
                result = audit_intraday(data)
                self.assertFalse(result["eligible"])
                self.assertIn(reason, result["reasons"])
                self.assertIsNone(result["target"])

    def test_delayed_attempt_freezes_original_setup_and_rejects_future_receipts(self):
        data = demo_intraday("us")
        data["attempt_utc"] = stamp(data["signal_end"], minutes=10)
        original = audit_intraday(data)
        late = {**data["minutes"][-1], "start": data["signal_end"], "high": 500, "low": 1,
                "received_at": stamp(data["signal_end"], minutes=1)}
        data["minutes"].insert(0, late)
        result = audit_intraday(data)
        self.assertEqual(result["minutes_excluded"], 1)
        for field in ("metrics", "label", "stop", "target"):
            self.assertEqual(result[field], original[field])
        late["received_at"] = stamp(data["attempt_utc"], microseconds=1)
        with self.assertRaises(ValueError):
            audit_intraday(data)

    def test_segment_receipts_and_attempt_clocks(self):
        data = demo_intraday("us")
        end = data["signal_end"]
        data["minutes"][-1]["received_at"] = data["decision_utc"]
        self.assertTrue(audit_intraday(data)["matched"])
        for change in (
            {"attempt_utc": stamp(end, minutes=5, microseconds=-1)},
            {"attempt_utc": stamp(data["segment_end"])},
            {"decision_utc": data["attempt_utc"]}, {"decision_utc": stamp(end, seconds=-1)},
            {"decision_utc": end}, {"decision_utc": "2025-01-08T12:00:00.1234567Z"},
            {"segment_start": stamp(data["segment_start"], minutes=1)},
            {"segment_end": "2025-01-08T12:00:00+04:60"}, {"signal_end": stamp(end, seconds=30)},
            {"timezone": "America/Invalid"}, {"timezone": "Asia/Tokyo"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit_intraday({**data, **change})
        for received in (stamp(end, microseconds=-1), stamp(data["decision_utc"], microseconds=1)):
            data["minutes"][-1]["received_at"] = received
            with self.assertRaises(ValueError):
                audit_intraday(data)

    def test_blocks_must_align_with_the_declared_segment_grid(self):
        data = demo_intraday("india")
        start = data["segment_start"]
        data["segment_start"] = stamp(start, minutes=-1)
        with self.assertRaisesRegex(ValueError, "five-minute grid"):
            audit_intraday(data)
        data["segment_start"] = stamp(start, minutes=-5)
        self.assertTrue(audit_intraday(data)["matched"])

    def test_identity_gaps_duplicates_and_unsupported_extremes(self):
        for change in ("gap", "duplicate", "other_issuer", "other_ticker", "start", "end", "high", "low"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                data = demo_intraday("us")
                rows = data["minutes"]
                if change == "gap":
                    rows.pop(54)
                elif change == "duplicate":
                    rows.append(dict(rows[52]))
                elif change == "other_issuer":
                    rows[5]["issuer"] = "OTHER"
                elif change == "other_ticker":
                    rows[3]["ticker"] = "XLON:OTHER"
                elif change in ("start", "end"):
                    rows[5 if change == "start" else 9]["volume"] = 0
                else:
                    rows[7].update(volume=0, **{change: 105 if change == "high" else 95})
                audit_intraday(data)
        data = demo_intraday("us")
        data["minutes"][7]["volume"] = 0
        self.assertTrue(audit_intraday(data)["matched"])

    def test_fields_and_precision_are_strict(self):
        for where, changes in (
            ("header", ({"synthetic": 1}, {"format": True}, {"reward_multiple": True}, {"reward_multiple": 3},
                        {"minimum_turnover": -1}, {"currency": "usd"}, {"unknown": None})),
            ("minute", ({"close": True}, {"volume": 1.5}, {"volume": -1}, {"volume": 10**18},
                        {"open": "100"}, {"open": 99.999999999}, {"low": 105}, {"high": float("inf")},
                        {"open": float("nan")}, {"received_at": "2025-01-08T10:15:00"})),
            ("record", ({"attempted": 0}, {"target": 110.00000001}, {"stop": 98.000000001},
                        {"stop": "98"}, {"label": "momentum"}, {"execution": True})),
        ):
            for change in changes:
                with self.subTest(where=where, change=change), self.assertRaises(ValueError):
                    data = demo_intraday("us")
                    {"header": data, "minute": data["minutes"][3], "record": data["record"]}[where].update(change)
                    audit_intraday(data)
        data.pop("record")
        with self.assertRaises(ValueError):
            audit_intraday(data)
