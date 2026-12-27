"""Synthetic daily target refusals with delayed exchange receipts."""

import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import _day, load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_funding import FundingOptions
from stock_pick_lab.horizon_interruptions import interrupt
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_replay import replay_horizons
from stock_pick_lab.horizon_sale import replay_sale
from tests.test_horizon_interruptions import observation
from tests.test_horizon_position import reserved, session
from tests.test_horizon_sale import action, bar, history, inputs


def delayed(n=15, offset=0, **profile):
    data = history(n, **profile)
    opening = datetime.fromisoformat(data["sessions"][201]["open"])
    receipt = opening + timedelta(microseconds=offset)
    bar(data, 1, high=108, volume=15000, received_at=receipt.isoformat())
    bar(data, 2, open=104, high=105)
    bar(data, 3, open=93, low=92)
    return data


def strict(data, multiple=1):
    return replay_sale(*inputs(data, multiple=multiple), retry_after_receipt=True)


class HorizonRetryTests(unittest.TestCase):
    def test_exact_receipt_is_too_late_even_if_the_missed_open_is_better(self):
        for n in (15, 90):
            for offset in (-1, 0, 1):
                data = delayed(n, offset)
                days = data["sessions"]
                legacy = replay_sale(*inputs(data))
                self.assertEqual(legacy["day"], days[201]["date"])
                self.assertNotIn("target_refusal_received_at", legacy)
                self.assertEqual(legacy, replay_sale(*inputs(data), retry_after_receipt=False))
                for multiple in (1, 2):
                    sale = strict(data, multiple)
                    index = 201 if offset < 0 else 202
                    self.assertEqual((sale["status"], sale["reason"]), ("completed", "target_retry"))
                    self.assertEqual(sale["target_trigger_day"], days[200]["date"])
                    self.assertEqual(sale["day"], days[index]["date"])
                    self.assertEqual(sale["win"], offset < 0)
                    self.assertAlmostEqual(sale["exit"], (104 if offset < 0 else 93) * (1 - .0005 * multiple))
                    self.assertEqual(datetime.fromisoformat(sale["target_refusal_received_at"]),
                                     datetime.fromisoformat(data["bars"][400]["received_at"]))
                    self.assertEqual(datetime.fromisoformat(sale["retry_opened_at"]),
                                     datetime.fromisoformat(days[index]["open"]))
                    self.assertEqual(datetime.fromisoformat(sale["label_available_at"]),
                                     datetime.fromisoformat(days[-1]["decision"]))
                    self.assertEqual(sale["retry_days"], [d["date"] for d in days[201:index+1]])
                    blocks = [a["blocked_by"] for a in sale["attempts"]]
                    expected = [] if offset < 0 else ["target_retry_not_yet_known"]
                    self.assertEqual(blocks, ["volume", *expected, None])

    def test_first_refusal_survives_newer_blockage_split_and_itemized_fees(self):
        fee = {"name": "ticket", "increment": .01, "fixed": 2}
        data = delayed(cost_bps=0, charges={"version": 1, "buy": [fee], "sell": [fee]})
        days = data["sessions"]
        bar(data, 2, open=97, low=96.5)
        bar(data, 3, open=110, high=115, low=99, volume=0, received_at=days[204]["open"])
        action(data, 4, kind="split", numerator=2, denominator=1)
        bar(data, 4, open=58, high=60, low=54, close=55)
        for multiple in (1, 2):
            sale = strict(data, multiple)
            self.assertEqual(sale["day"], days[203]["date"])
            self.assertEqual(sale["exit_quantity"], 2 * sale["quantity"])
            self.assertEqual(sale["costs"], 4 * multiple)
            self.assertEqual(sale["attempts"][-1]["raw"], 54)
            self.assertEqual(sale["attempts"][-1]["opening"], 58)
            self.assertEqual([a["blocked_by"] for a in sale["attempts"]],
                             ["volume", "target_retry_not_yet_known", "locked", None])
            self.assertTrue(sale["win"])

    def test_no_trigger_override_or_extension_after_blocked_stop_or_final_open(self):
        for reason in ("stop", "waiting_stop", "final"):
            data = delayed()
            if reason == "stop":
                bar(data, 1, low=96)
            elif reason == "waiting_stop":
                bar(data, 2, low=96)
            else:
                bar(data, 1, received_at=data["sessions"][-1]["open"])
                bar(data, 3, open=101, low=99)
            sale = strict(data)
            self.assertEqual(sale["status"], "unresolved")
            self.assertIsNone(sale["net_pnl"])
            self.assertIsNone(sale["retry_opened_at"])
            self.assertNotIn("sale_labels", sale)
            if reason == "final":
                self.assertEqual(sale["day"], data["sessions"][-1]["date"])
                self.assertEqual(sale["reason"], "target_retry_not_yet_known")
            else:
                self.assertEqual(sale["day"], data["sessions"][200 if reason == "stop" else 201]["date"])
        with self.assertRaises(ValueError):
            replay_sale(*inputs(data), retry_after_receipt=1)

    def test_recovered_prefix_and_funded_daily_cutoff_cannot_use_a_late_bar(self):
        data = delayed()
        for gap in (3, 4):
            args = observation(data, gap=gap)
            result = interrupt(*args, retry_after_receipt=True)
            for cost in ("normal", "doubled"):
                sale = result[cost]
                self.assertEqual(sale["status"], "unresolved" if gap == 3 else "completed")
                self.assertEqual(sale["win"], None if gap == 3 else False)
        view, args = reserved(data)
        decision = HorizonPosition(*args).advance(session(view, 1))
        self.assertEqual((decision["status"], decision["reason"]), ("unresolved", "missing_session"))

    def test_replay_identifier_and_audit_are_distinct_when_no_retry_is_required(self):
        with TemporaryDirectory() as folder:
            args = ["demo", "--format", "interrupted", "--market", "us", "--output", str(Path(folder) / "demo")]
            demo = run(parser().parse_args(args))
            market = load_evidence(demo["evidence"], _day(demo["as_of"])).market(selector="full")
            history = load_forecast_history(market, Path(demo["book"]), demo["study_id"])
            options = {"rsi_momentum": True, "funding": FundingOptions(), "detail_limit": 0}
            with self.assertRaises(ValueError):
                replay_horizons(market, history, retry_after_receipt=1)
            before = replay_horizons(market, history, **options)
            after = replay_horizons(market, history, retry_after_receipt=True, **options)
        self.assertTrue(after["retry_after_receipt"])
        self.assertNotIn("retry_after_receipt", before)
        self.assertNotEqual(before["evidence_id"], after["evidence_id"])
        self.assertEqual(before["reservation_set_id"], after["reservation_set_id"])
        self.assertEqual(before["funded"]["scenarios"], after["funded"]["scenarios"])
        for period in ("swing", "positional"):
            self.assertNotIn("retry_timing", before[period])
            section = after[period]
            for vintage in ("original", "latest", "recovery"):
                for cost in ("normal", "doubled"):
                    report = section["retry_timing"][vintage][cost]
                    self.assertEqual(report["reviewed"], section["mature"])
                    self.assertEqual(report["premature_openings"], 0)
