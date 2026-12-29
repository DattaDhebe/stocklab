"""Receipt audits preserve every required date without issuing a partial grade."""

import asyncio
import json
import subprocess
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.snapshot import capture, evaluate
from tests.test_snapshot_diagnostics import population


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "prices.json"
        self.record = self.root / "original.snapshot.json"
        self.data = population(2)
        self.days = [s["date"] for s in self.data["sessions"]]
        original = Evidence(_Manifest(self.data), date.fromisoformat(self.days[199]), None)
        self.names = capture(original.market(), self.record, limit=2, economic=True)["selected"]
        self.assertEqual(len(self.names), 2)

    def bar(self, n, ticker=None):
        return next(b for b in self.data["bars"]
                    if b["ticker"] == (ticker or self.names[0]) and b["date"] == self.days[199+n])

    def args(self, n=5):
        self.file.write_text(json.dumps(self.data), encoding="utf8")
        return ["audit-forward", "--snapshot", str(self.record), "--evidence", str(self.file),
                "--as-of", self.days[199+n]]

    def audit(self, n=5):
        return run(parser().parse_args(self.args(n)))

    def test_mixed_invalid_conflicting_missing_and_future(self):
        self.bar(1).update(volume=123.5, close=0)
        self.data["bars"].remove(self.bar(2))
        self.data["bars"].append(dict(self.bar(3), high=500))
        self.bar(5)["open"] = False
        audit = self.audit(4)
        self.assertEqual(audit["selected"], self.names)
        first, second = audit["picks"]
        self.assertEqual([s["status"] for s in first["sessions"]],
                         ["invalid", "missing", "conflict", "observed", "future"])
        self.assertEqual(first["sessions"][0]["reasons"], ["invalid_ohlc", "invalid_volume"])
        self.assertEqual([s["date"] for s in second["sessions"]], self.days[200:])
        self.assertEqual(second["counts"], {"observed": 4, "future": 1})
        self.assertEqual(sum(audit["counts"].values()), 10)
        self.assertFalse(audit["complete"])
        self.assertFalse(audit["verified_accuracy"])
        self.assertFalse(audit["trading_authority"])
        self.assertFalse({"outcomes", "choices", "path_digest", "score", "normal", "doubled"} & audit.keys())
        for row in first["sessions"]:
            self.assertEqual(row["received_at"] is not None, row["status"] == "observed")
        with self.assertRaises(ValueError):
            load_evidence(self.file, date.fromisoformat(self.days[-1]))

    def test_precision_loss_does_not_collapse_the_audit_or_round_away_a_bad_value(self):
        self.bar(1)["close"] = "replace"
        args = self.args()
        text = self.file.read_text().replace('"replace"', "120.00000000000000000000001")
        self.file.write_text(text)
        first, second = run(parser().parse_args(args))["picks"]
        self.assertEqual(first["sessions"][0]["reasons"], ["invalid_ohlc"])
        self.assertEqual(second["counts"], {"observed": 5})
        self.file.write_text(text.replace('"cost_bps": 17', '"cost_bps": 17.00000000000000000000001'))
        with self.assertRaises(ValueError):
            run(parser().parse_args(args))

    def test_bad_correction_becomes_visible_only_on_receipt_and_never_falls_back(self):
        old = self.audit(4)
        invalid = dict(self.bar(1), received_at=self.bar(5)["received_at"], revision=1, volume=True)
        self.data["bars"].append(invalid)
        self.assertEqual(old, self.audit(4))
        latest = self.audit()
        self.assertEqual(latest["picks"][0]["counts"], {"invalid": 1, "observed": 4})
        self.assertIsNone(latest["picks"][0]["sessions"][0]["received_at"])
        # Only rearrange the later receipts. The original input is immutable.
        self.data["bars"].insert(-3, self.data["bars"].pop())
        self.assertEqual(self.audit(), latest)

    def test_provider_dispute_with_unchanged_numbers_withholds_both_grades(self):
        fifth = self.bar(5)
        self.data["bars"].append(dict(fifth))
        self.assertTrue(self.audit()["complete"])
        fifth["disputed"] = True
        audit = self.audit()
        self.assertFalse(audit["complete"])
        last = audit["picks"][0]["sessions"][-1]
        self.assertEqual((last["status"], last["reasons"], last["received_at"]),
                         ("conflict", ["price_conflict"], None))
        self.assertTrue(audit["picks"][1]["complete"])
        market = load_evidence(self.file, date.fromisoformat(self.days[-1])).market()
        report = evaluate(market, self.record)
        self.assertEqual(report["session_audit"], audit)
        for cost in ("normal", "doubled"):
            stats = report[cost]["picks"]
            self.assertEqual((stats["completed"], stats["unresolved"]), (1, 1))
            self.assertIsNone(report[cost]["vs_benchmark"]["mean_excess_pp"])

    def test_disputed_benchmark_and_invalid_metadata_are_never_repaired(self):
        self.bar(1, self.data["benchmark"])["disputed"] = True
        audit = self.audit()
        self.assertEqual(audit["benchmark"]["counts"], {"observed": 4, "conflict": 1})
        self.assertEqual(audit["counts"], {"observed": 10})
        for value in (0, 1, None, "true"):
            self.bar(2).update(disputed=value, volume=-1)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "dispute"):
                self.audit()

    def test_valid_correction_withdrawal_and_wrong_issuer(self):
        self.data["bars"].append(dict(self.bar(1), revision=1, high=230, received_at=self.bar(2)["received_at"]))
        self.data["bars"].append(dict(self.bar(2), revision=1, withdrawn=True, received_at=self.bar(3)["received_at"]))
        self.bar(3)["issuer"] = "NEW"
        self.bar(4)["volume"] = 0
        report = self.audit()
        rows = report["picks"][0]["sessions"]
        self.assertEqual([s["status"] for s in rows], ["observed", "withdrawn", "conflict", "observed", "observed"])
        self.assertEqual(rows[2]["reasons"], ["issuer_conflict"])
        self.assertEqual(rows[0]["received_at"], self.audit(2)["picks"][0]["sessions"][1]["received_at"])
        view = load_evidence(self.file, date.fromisoformat(self.days[-1])).market()
        self.assertEqual(evaluate(view, self.record)["session_audit"], report)

    def test_no_calendar_extension_and_unreported_day_are_distinct(self):
        self.data["sessions"] = self.data["sessions"][:-2]
        self.data["bars"] = [b for b in self.data["bars"] if b["date"] <= self.days[202]]
        original = Evidence(_Manifest(self.data), date.fromisoformat(self.days[199]), None)
        self.record = self.root / "short.snapshot.json"
        capture(original.market(), self.record, limit=2, economic=True)
        self.data["bars"].remove(self.bar(2))
        checks = self.audit(3)["picks"][0]["sessions"]
        self.assertEqual([r["status"] for r in checks], ["observed", "missing", "observed",
                                                        "unscheduled", "unscheduled"])
        self.assertIsNone(checks[-1]["date"])

    def test_benchmark_is_separate_and_a_complete_audit_has_no_score(self):
        result = self.audit()
        self.assertTrue(result["complete"])
        self.assertEqual(result["counts"], {"observed": 10})
        self.assertEqual(result["data_kind"], "synthetic_or_mixed")
        self.bar(1, self.data["benchmark"])["volume"] = 10**18
        result = self.audit()
        self.assertFalse(result["complete"])
        self.assertEqual(result["benchmark"]["counts"], {"observed": 4, "invalid": 1})
        self.assertEqual(result["counts"], {"observed": 10})

    def test_missing_or_impossible_receipts_block_each_dated_grade(self):
        from stock_pick_lab.economics import _fill, capture_choices
        from stock_pick_lab.shortlist import _direction
        from tests.test_horizon_sale import history, inputs

        for when in ("missing", "future", "early"):
            market, row, signal, period, terms, *_ = inputs(history(5))
            plan, = capture_choices(market, index=199)["choices"]
            evidence = market.evidence
            for key in (row["ticker"], market.benchmark):
                if when == "missing":
                    del evidence.received[key][period[2]]
                elif when == "early":
                    evidence.received[key][period[2]] = evidence._source.calendar[period[2]].opening
                else:
                    evidence.received[key][period[2]] = evidence.cutoff + timedelta(microseconds=1)
            with self.subTest(when=when):
                self.assertEqual(_direction(market, row, signal, period, terms), "unknown")
                self.assertIsNone(terms.benchmark_return(market, period))
                fill = _fill(market, plan, signal, period, terms)
                self.assertEqual((fill.status, fill.reason, fill.day), ("unresolved", "missing_session", period[2]))
                self.assertIsNone(fill.net)

    def test_clock_calendar_and_saved_history_cannot_be_quarantined(self):
        for field, value in (("date", "bad"), ("received_at", "bad"), ("revision", True),
                             ("received_at", self.bar(1)["received_at"])):
            row = self.bar(3)
            saved = row.copy()
            row.update({field: value, "volume": -1})
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.audit()
            row.clear()
            row.update(saved)
        self.bar(0)["volume"] = False
        with self.assertRaises(ValueError):
            self.audit()
        self.bar(0)["volume"] = 300000
        self.data["sessions"][-1]["decision"] = self.data["sessions"][-1]["decision"].replace("16:05", "16:06")
        with self.assertRaises(ValueError):
            self.audit()

    def test_immutable_mcp_audit_accepts_no_paths_and_has_no_grading_tools(self):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.skipTest("Install the MCP extra")
        self.bar(2)["volume"] = 123.5
        args = [sys.executable, "-B", "-m", "stock_pick_lab", *self.args()]
        expected = json.loads(subprocess.check_output(args, timeout=30))

        async def check():
            params = StdioServerParameters(command=args[0], args=[*args[1:], "--serve"])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = (await client.list_tools()).tools
                self.assertEqual(tool.name, "audit_forward")
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                self.file.write_text("changed")
                response = await client.call_tool(tool.name, {})
                self.assertFalse(response.isError)
                self.assertEqual(response.structuredContent, expected)

        asyncio.run(check())
