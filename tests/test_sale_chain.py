"""Fictional pre-sale holdings, prints and independent execution claims."""

import json
import sys
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.demo import write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.paper_sales import review_sales
from stock_pick_lab.sale_chain import write_chain_demo
from tests.test_evidence import fixture


def stamp(value, **delta):
    return (datetime.fromisoformat(value).astimezone(UTC) + timedelta(**delta)).isoformat()


def _missing_purchase_inputs(root, venue):
    panel, path = root / f"{venue} prices.json", root / f"{venue} sales.json"
    write_evidence_demo(panel, venue)
    demo = write_chain_demo(path, venue)
    data = json.loads(path.read_bytes())
    data["purchase_checks"] = []
    path.write_text(json.dumps(data), encoding="utf-8")
    args = ["--evidence", str(panel), "--as-of", demo["as_of"], "--paper-sales", str(path)]
    return args, {p: p.read_bytes() for p in (panel, path)}


def records(lot, event, mark, pnl, pct):
    entry, sale = lot["entry"], lot["exit"]
    common = {"lot_id": lot["id"], "entry_id": entry["id"], "ticker": lot["ticker"],
              "issuer": lot["issuer"], "opened_at": entry["received_at"]}
    position = {**common, "id": "p1", "entry_at": entry["filled_at"], "entry_price": entry["price"],
                "entry_quantity": entry["quantity"], "entry_fee": entry["fee"], "bar_at": event,
                "marked_at": event, "received_at": event, "mark_price": mark, "quantity": entry["quantity"]}
    execution = {**common, "id": "e1", "position_id": position["id"], "exit_id": sale["id"],
                 "previous_event_at": event, "print_at": sale["filled_at"], "received_at": sale["received_at"],
                 "price": sale["price"], "quantity": sale["quantity"], "fee": sale["fee"]}
    sale.update(execution_id=execution["id"], reported_price_pnl=pnl, reported_price_return_pct=pct)
    return position, execution


class SaleChainTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "ledger.json"
        self.data = fixture(count=8)
        for bar in self.data["bars"][::2]:
            bar.update(open=100, low=90, high=120, close=105, volume=200)
        self.days = days = self.data["sessions"]
        self.entry = {"id": "buy", "filled_at": days[1]["open"], "received_at": stamp(days[1]["open"], seconds=1),
                      "price": "100", "quantity": 2, "fee": "0"}
        self.exit = {"id": "sell", "filled_at": stamp(days[3]["open"], hours=2),
                     "received_at": stamp(days[3]["open"], hours=2, minutes=2),
                     "price": "101", "quantity": 2, "fee": "0"}
        self.lot = {"id": "one", "ticker": "XNAS:007.A", "issuer": "CITY", "entry": self.entry, "exit": self.exit}
        self.hold, self.fill = records(self.lot, days[2]["close"], "105", "2", "1")
        self.book = {k: self.data[k] for k in ("source_id", "calendar_id", "exchange", "currency", "unit_scale")}
        self.book.update(format=3, kind="paper_sales", synthetic=True, lots=[self.lot],
                         positions=[self.hold], executions=[self.fill])

    def audit(self, index=-1, *, limit=20):
        market = Evidence(_Manifest(self.data), date.fromisoformat(self.days[index]["date"]), None).market()
        self.path.write_text(json.dumps(self.book), encoding="utf-8")
        return review_sales(market, self.path, detail_limit=limit)

    def unavailable(self, reason=None):
        report = self.audit()
        self.assertEqual(report["states"], {"unavailable": 1})
        self.assertEqual(report["economic"]["completed"], 0)
        self.assertIsNone(report["price"]["win_rate_pct"])
        self.assertIsNone(report["details"][0]["sale_labels"])
        if reason:
            self.assertEqual(report["details"][0]["reason"], reason)

    def test_exact_clocks_quiet_hold_and_optional_volume(self):
        self.hold["marked_at"] = self.hold["received_at"] = stamp(self.exit["filled_at"], microseconds=1)
        self.fill["previous_event_at"] = stamp(self.hold["bar_at"])
        self.fill["print_at"] = self.exit["filled_at"].replace("+00:00", ".000000000Z")
        report = self.audit()
        self.assertEqual(report["price"]["wins"], 1)
        self.assertEqual(report["chain"]["matched_sales"], 1)
        self.assertEqual(report["review_id"], self.audit(limit=0)["review_id"])
        for quantity in (2, 200):
            self.fill["volume"] = quantity
            self.assertEqual(self.audit()["price"], report["price"])
        for quantity in (0, 1, 201, True, None):
            self.fill["volume"] = quantity
            self.unavailable("execution_volume")
        del self.fill["volume"]
        self.data["bars"][6]["volume"] = 1
        self.unavailable()

    def test_inconsistent_chain_withholds_both_outcomes_even_without_volume(self):
        for row, key, value in (
            (self.hold, "entry_at", stamp(self.entry["filled_at"], microseconds=1)),
            (self.hold, "opened_at", stamp(self.entry["received_at"], microseconds=1)),
            (self.hold, "issuer", "NEW"), (self.hold, "entry_price", "99"), (self.hold, "entry_fee", "1"),
            (self.hold, "entry_quantity", 1), (self.hold, "quantity", 1), (self.hold, "mark_price", "104"),
            (self.hold, "bar_at", self.days[1]["close"]),
            (self.hold, "marked_at", stamp(self.hold["bar_at"], microseconds=-1)),
            (self.hold, "received_at", stamp(self.exit["received_at"], microseconds=1)),
            (self.fill, "opened_at", self.entry["filled_at"]), (self.fill, "quantity", 3),
            (self.fill, "exit_id", "changed"), (self.fill, "position_id", "another"),
            (self.fill, "ticker", "XNAS:007"), (self.fill, "price", "102"), (self.fill, "fee", "0.01"),
            (self.fill, "print_at", stamp(self.exit["filled_at"], microseconds=1)),
            (self.fill, "received_at", stamp(self.exit["filled_at"], microseconds=-1)),
            (self.fill, "received_at", stamp(self.exit["received_at"], microseconds=1)),
            (self.exit, "execution_id", "wrong"),
        ):
            with self.subTest(key=key, value=value):
                old = row[key]
                row[key] = value
                self.unavailable()
                row[key] = old
        for at in (self.days[0]["close"], self.exit["filled_at"]):
            self.hold.update(bar_at=at, marked_at=at, received_at=at)
            self.fill["previous_event_at"] = at
            self.unavailable()

    def test_unknown_previous_bar_or_untraded_mark_cannot_support_an_exit(self):
        self.data["bars"][4]["volume"] = 0
        self.unavailable()
        del self.data["bars"][4]
        self.unavailable()

    def holding_event(self, **changes):
        row = {k: self.hold[k] for k in ("lot_id", "entry_id", "ticker", "issuer", "opened_at", "quantity")}
        row.update(id="held-1", kind="hold", event_at=self.hold["bar_at"], price=self.hold["mark_price"],
                   received_at=self.hold["received_at"])
        row.update(changes)
        self.book.setdefault("holding_events", []).append(row)
        return row

    def test_independent_hold_or_refusal_survives_both_restored_clocks(self):
        sold = self.exit["filled_at"]
        event = self.holding_event(price="101", received_at=stamp(sold, seconds=10))
        for kind in ("hold", "unfilled_exit"):
            event["kind"] = kind
            for offset in (1, 0):
                with self.subTest(kind=kind, offset=offset):
                    event["event_at"] = stamp(sold, microseconds=offset)
                    self.unavailable("holding_clock")
            event["event_at"] = stamp(sold, microseconds=-1)
            report = self.audit()
            self.assertEqual(report["economic"]["wins"], 1)
            self.assertEqual(report["chain"]["holding_events"], 1)
            self.assertEqual(report["details"][0]["holding_events"], {"hold": int(kind == "hold"),
                                                                    "unfilled_exit": int(kind == "unfilled_exit")})
            self.assertNotIn(event["id"], str(report))
            self.assertEqual(report["review_id"], self.audit(limit=0)["review_id"])
        self.fill["received_at"] = stamp(event["received_at"], microseconds=-1)
        self.unavailable("holding_clock")

    def test_consumed_print_cannot_conflict_with_the_mark_or_be_used_for_a_shortage(self):
        at = stamp(self.days[2]["close"], minutes=-1)
        self.hold["bar_at"] = self.fill["previous_event_at"] = at
        event = self.holding_event(price="105.00")
        self.assertEqual(self.audit()["price"]["wins"], 1)
        event["price"] = "104.9999999999999999999999"
        self.unavailable("holding_mark")
        event["price"] = "105"
        self.hold["marked_at"] = stamp(event["received_at"], microseconds=-1)
        self.unavailable("holding_mark")
        self.hold["marked_at"] = event["received_at"]
        shortage = {k: v for k, v in event.items() if k not in ("price", "kind")}
        self.book["holding_shortages"] = [dict(shortage, id="short-1", session_volume=1)]
        self.unavailable("holding_clock")
        self.book["holding_shortages"][0]["event_at"] = stamp(at, seconds=1)
        self.assertEqual(self.audit()["price"]["wins"], 1)

    def test_retained_events_respect_receipt_cutoffs_and_do_not_close_open_lots(self):
        self.book["holding_events"] = []
        before, final = self.audit(2), self.audit()
        event = self.holding_event(event_at=self.exit["filled_at"], price="101",
                                   received_at=stamp(self.exit["received_at"], microseconds=1))
        self.assertEqual(before, self.audit(2))
        self.assertEqual(final, self.audit())
        event.update(recovered_at=event["received_at"], received_at=self.exit["filled_at"])
        self.assertEqual(final, self.audit())
        event["recovered_at"] = self.exit["received_at"]
        self.unavailable("holding_clock")
        self.lot["exit"] = None
        self.book["executions"] = []
        self.unavailable("holding_mark")
        self.hold.update(bar_at=event["event_at"], marked_at=event["received_at"],
                         received_at=event["received_at"], mark_price=event["price"])
        self.assertEqual(self.audit()["states"], {"open": 1})
        self.hold["quantity"] = 3
        self.unavailable("holding_mark")
        self.hold["quantity"] = 2
        self.hold["entry_id"] = "other"
        self.unavailable("holding_unverified")
        self.book["positions"] = []
        self.assertEqual(self.audit()["states"], {"open": 1})
        self.assertIsNone(self.audit()["economic"]["win_rate_pct"])

    def test_hold_uses_original_listing_and_session_evidence(self):
        event = self.holding_event()
        for key, value in (("ticker", "XLON:007.A"), ("issuer", "another"), ("entry_id", "other"),
                           ("opened_at", self.entry["filled_at"]), ("quantity", True), ("quantity", 1),
                           ("event_at", self.entry["received_at"]), ("kind", "filled"), ("price", "104"),
                           ("recovered_at", stamp(event["received_at"], seconds=-1)),
                           ("event_at", stamp(event["received_at"], microseconds=1))):
            with self.subTest(key=key, value=value):
                self.book["holding_events"] = [dict(event, **{key: value})]
                self.unavailable("holding_unverified")
        self.book["holding_events"] = [event, dict(event, id="repeat")]
        self.unavailable("holding_unverified")
        self.book["holding_events"] = [event]
        other = self.holding_event(id="earlier", event_at=self.days[1]["close"], received_at=self.days[1]["close"])
        result = self.audit()
        self.book["holding_events"].reverse()
        self.assertEqual(self.audit(), result)
        other["id"] = event["id"]
        self.unavailable("holding_unverified")
        other.update(id="unused", lot_id="unmatched")
        self.assertEqual(self.audit()["chain"]["unmatched_holding_events"], 1)
        self.book["holding_events"] = {}
        with self.assertRaises(ValueError):
            self.audit()

    def test_repeated_and_missing_records_cannot_be_replaced_by_a_summary(self):
        for group in ("executions", "positions"):
            saved = self.book[group]
            self.book[group] = []
            self.unavailable()
            self.book[group] = saved + [{**saved[0], "id": "another"}]
            self.unavailable()
            self.book[group] = saved
        for key in ("reported_price_pnl", "reported_price_return_pct", "execution_id"):
            saved = self.exit.pop(key)
            self.unavailable()
            self.exit[key] = saved
        self.book["format"] = 1
        with self.assertRaises(ValueError):
            self.audit()

    def test_same_lot_opening_under_new_ids_is_ambiguous(self):
        other = deepcopy(self.lot)
        other["id"], other["entry"]["id"], other["exit"]["id"] = "two", "buy2", "sell2"
        other["exit"].update(execution_id="e2", filled_at=stamp(self.exit["filled_at"], seconds=10))
        self.book["lots"].append(other)
        self.book["positions"].append(dict(self.hold, lot_id="two", entry_id="buy2", id="p2"))
        self.book["executions"].append(dict(self.fill, id="e2", lot_id="two", entry_id="buy2", exit_id="sell2",
                                            print_at=other["exit"]["filled_at"], position_id="p2"))
        report = self.audit()
        self.assertEqual(report["chain"]["disputed_sales"], 2)
        self.assertEqual(report["price"]["without_result"], 2)
        self.assertEqual(report["economic"]["completed"], 0)

    def test_unmatched_and_reused_references_even_with_distinct_lot_ids(self):
        self.hold["entry_id"] = self.fill["entry_id"] = "another-buy"
        report = self.audit()
        self.assertEqual(report["chain"]["unmatched_positions"], 1)
        self.assertEqual(report["chain"]["unmatched_executions"], 1)
        self.assertEqual(report["price"]["completed"], 0)
        self.hold["entry_id"] = self.fill["entry_id"] = "buy"
        extra = dict(self.fill, id="other", entry_id="buy2", exit_id="sell2", lot_id="two",
                     opened_at=stamp(self.entry["received_at"], seconds=1),
                     print_at=stamp(self.fill["print_at"], seconds=1))
        self.book["executions"].append(extra)
        self.unavailable("ambiguous_chain")
        extra["position_id"] = "p2"
        extra["print_at"] = self.fill["print_at"].replace("+00:00", "Z")
        self.unavailable("ambiguous_chain")
        extra["print_at"] = stamp(self.fill["print_at"], seconds=1)
        original = self.audit()
        self.assertEqual(original["price"]["wins"], 1)
        self.assertEqual(original["chain"]["unmatched_executions"], 1)
        self.book["executions"].reverse()
        self.assertEqual(original, self.audit())

    def test_exact_boundary_print_and_receipt_precision(self):
        self.exit["filled_at"] = self.fill["print_at"] = self.days[3]["open"]
        self.unavailable("chain_bar")
        self.exit["filled_at"] = self.fill["print_at"] = stamp(self.days[3]["open"], seconds=5)
        self.assertEqual(self.audit()["price"]["wins"], 1)
        self.fill["print_at"] = self.fill["print_at"].replace("+00:00", ".000000001Z")
        self.unavailable()
        self.fill["received_at"] = self.fill["print_at"]
        with self.assertRaises(ValueError):
            self.audit()

    def test_future_claims_do_not_change_digests_or_control_earlier_receipts(self):
        prior = self.audit(2)
        self.assertEqual(prior["states"], {"open": 1})
        self.assertEqual(prior["chain"]["visible_executions"], 0)
        self.exit["reported_price_return_pct"] = "9"
        self.fill["price"] = "999"
        self.assertEqual(prior, self.audit(2))
        self.exit["reported_price_return_pct"], self.fill["price"] = "1", "101"
        original = self.audit(4)
        future = self.days[5]["close"]
        for group in ("executions", "positions"):
            self.book[group].append(dict(self.book[group][0], received_at=future))
        self.assertEqual(original, self.audit(4))
        self.unavailable()

    def test_exact_return_cash_basis_and_sign_before_rounding(self):
        self.entry["fee"] = self.hold["entry_fee"] = "1"
        self.exit.update(reported_price_pnl="1", reported_price_return_pct="0.497512437810945274")
        self.assertEqual(self.audit()["price"]["wins"], 1)
        self.exit["reported_price_return_pct"] = "0.5"
        self.unavailable("price_return_conflict")
        self.exit["price"] = self.fill["price"] = "100.5"
        self.exit["fee"] = self.fill["fee"] = "1e-57"
        self.exit["reported_price_pnl"] = "-1e-57"
        for label in ("0", "4.97512437810945274e-58", "-4.97512437810945273e-58"):
            self.exit["reported_price_return_pct"] = label
            self.unavailable("price_return_conflict")
        self.exit["reported_price_return_pct"] = "-4.97512437810945274e-58"
        with localcontext() as context:
            context.prec = 3
            context.traps[Inexact] = True
            report = self.audit()
        self.assertEqual(report["price"]["losses"], 1)
        self.assertEqual(Decimal(report["price"]["net_pnl"]), Decimal("-1e-57"))
        self.exit["reported_price_pnl"] = "0"
        self.unavailable("price_pnl_conflict")

    def test_full_precision_and_invalid_reported_amounts_stay_in_counts(self):
        self.exit["price"] = self.fill["price"] = "100.123456789012345678901"
        self.exit.update(reported_price_pnl="0.246913578024691357802", reported_price_return_pct="0.123456789012345678901")
        self.assertEqual(self.audit()["economic"]["wins"], 1)
        self.exit["reported_price_return_pct"] = "0.123456789012345679"
        self.assertEqual(self.audit()["economic"]["wins"], 1)
        for key, reason in (("reported_price_pnl", "price_pnl_conflict"),
                            ("reported_price_return_pct", "price_return_conflict")):
            value = self.exit[key]
            for malformed in (True, None, 1, "NaN", "1_0", ""):
                self.exit[key] = malformed
                self.unavailable(reason)
            self.exit[key] = value

    def test_pre_and_post_split_holding_and_dividend_are_independent(self):
        self.data["actions"] = [{"ticker": self.lot["ticker"], "issuer": "CITY", "kind": "split",
                                 "known_at": self.days[1]["close"], "ex_date": self.days[2]["date"],
                                 "numerator": 2, "denominator": 1}]
        for bar in self.data["bars"][4::2]:
            for field in ("open", "high", "low", "close"):
                bar[field] /= 2
        self.exit.update(quantity=4, price="50.5")
        self.fill.update(quantity=4, price="50.5")
        self.hold.update(quantity=4, mark_price="52.5")
        self.assertEqual(self.audit()["price"]["wins"], 1)
        retained = self.holding_event()
        self.assertEqual(self.audit()["price"]["wins"], 1)
        retained["quantity"] = 2
        self.unavailable("holding_unverified")
        retained["quantity"] = 4
        self.hold["quantity"] = 2
        self.unavailable()
        self.hold.update(mark_price="105", bar_at=self.days[1]["close"])
        self.fill["previous_event_at"] = self.hold["bar_at"]
        self.assertEqual(self.audit()["price"]["wins"], 1)
        self.data["actions"].append({"ticker": self.lot["ticker"], "issuer": "CITY", "kind": "dividend",
                                     "known_at": self.days[2]["close"], "ex_date": self.days[3]["date"],
                                     "amount": 1})
        self.assertEqual(self.audit()["states"], {"pending_income": 1})
        self.assertIsNone(self.audit()["economic"]["net_pnl"])

    def test_same_linked_decision_checks_and_no_learning(self):
        from tests.test_forecast_sales import ForecastSaleTests

        case = ForecastSaleTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        buy, sell = case.lot["entry"], case.lot["exit"]
        bar = case.market.series[case.lot["ticker"]][case.market.sessions[254]]
        sell["price"] = str(bar.close)
        cash = Decimal(str(bar.close)) - Decimal(buy["price"])
        with localcontext(prec=18):
            pct = 100 * cash / Decimal(buy["price"])
        pos, execution = records(case.lot, buy["filled_at"], buy["price"], str(cash), str(pct))
        case.data.update(format=3, positions=[pos], executions=[execution])
        result = case.audit()
        self.assertEqual(result["decisions"]["linked_lots"], 1)
        self.assertEqual(result["economic"]["completed"], 1)
        self.assertFalse(result["automatic_promotion"] or result["verified_forward"] or result["verified_accuracy"])
        case.link["accepted"] = False
        result = case.audit()
        self.assertEqual(result["decisions"]["disputed_lots"], 1)
        self.assertEqual(result["reasons"], {"decision_rejected": 1})
        self.assertEqual(result["economic"]["completed"], 0)
        with self.assertRaises(ValueError):
            review_sales(case.market, case.sales)

    def test_cli_missing_purchase_checks_withhold_open_and_closed_lots_before_grading(self):
        cli = parser()
        for venue in ("us", "uk", "japan", "india"):
            with self.subTest(venue=venue):
                args, original = _missing_purchase_inputs(self.root, venue)
                report = run(cli.parse_args(["review-sales", *args]))
                self.assertEqual(report["version"], 3)
                self.assertEqual(report["states"], {"unavailable": 5})
                self.assertEqual(report["reasons"], {"purchase_missing": 5})
                self.assertEqual(report["chain"]["disputed_sales"], 4)
                self.assertEqual(report["chain"]["matched_sales"], 0)
                self.assertEqual(report["chain"]["conflicted_open_lots"], 1)
                self.assertEqual(len(report["details"]), 5)
                self.assertEqual(sum(r["exit"] is None for r in report["details"]), 1)
                for row in report["details"]:
                    self.assertEqual(row["reason"], "purchase_missing")
                    self.assertIsNone(row["sale_labels"])
                for basis in ("price", "economic"):
                    self.assertEqual(report[basis]["completed"], 0)
                    self.assertEqual(report[basis]["wins"], 0)
                    self.assertEqual(report[basis]["without_result"], 5)
                    self.assertIsNone(report[basis]["win_rate_pct"])
                self.assertEqual(original, {p: p.read_bytes() for p in original})

    def test_retained_release_removes_the_disputed_win_in_every_market(self):
        cli = parser()
        for venue in ("us", "uk", "japan", "india"):
            with self.subTest(venue=venue):
                panel, path = self.root / (venue + ".prices"), self.root / (venue + ".json")
                write_evidence_demo(panel, venue)
                demo = run(cli.parse_args(["demo", "--market", venue, "--format", "sale-approvals",
                                           "--output", str(path)]))
                self.assertEqual(demo["format"], "sale-approvals")
                args = ["review-sales", "--evidence", str(panel), "--as-of", demo["as_of"], "--paper-sales", str(path)]
                original = path.read_bytes()
                result = run(cli.parse_args(args))
                self.assertEqual(original, path.read_bytes())
                self.assertEqual(result["chain"]["purchase_conflicts"], {"proposal_closed": 1})
                self.assertEqual(result["states"], {"completed": 2, "open": 1, "unavailable": 2})
                self.assertEqual(result["reasons"]["purchase_unverified"], 1)
                self.assertEqual(result["economic"]["wins"], 0)
                self.assertEqual(result["economic"]["losses"], 1)
                self.assertEqual(result["economic"]["breakeven"], 1)
                self.assertEqual(result["price"]["completed"], 2)
                summary = run(cli.parse_args([*args, "--sales-limit", "0"]))
                self.assertEqual(result["review_id"], summary["review_id"])
                self.assertEqual(result["chain"], summary["chain"])
                self.assertNotIn("demo-proposal", json.dumps(result))
                self.assertFalse(result["verified_accuracy"])
                self.assertTrue(result["synthetic"])

    def test_international_demo_with_and_without_volume(self):
        for venue in ("us", "uk", "japan", "india"):
            path, panel = self.root / venue, self.root / (venue + ".prices")
            write_evidence_demo(panel, venue)
            meta = write_chain_demo(path, venue)
            result = review_sales(load_evidence(panel, date.fromisoformat(meta["as_of"])).market(), path)
            self.assertEqual(result["version"], 3)
            self.assertTrue(result["synthetic"])
            self.assertEqual(result["states"], {"open": 1, "completed": 3, "unavailable": 1})
            self.assertEqual(result["reasons"]["price_return_conflict"], 1)
            self.assertEqual(result["price"]["wins"], 1)
            self.assertEqual(result["price"]["losses"], 1)
            self.assertEqual(result["price"]["breakeven"], 1)
            self.assertEqual(result["chain"]["matched_sales"], 3)
            book = json.loads(path.read_bytes())
            self.assertNotIn("purchase_checks", book)
            self.assertTrue(any("volume" not in x for x in book["executions"]))
            position, execution = book["positions"][0], book["executions"][0]
            held = {k: position[k] for k in ("lot_id", "entry_id", "ticker", "issuer", "opened_at", "quantity")}
            held.update(id="retained", kind="unfilled_exit", event_at=execution["print_at"],
                        received_at=execution["received_at"], price=execution["price"])
            book["holding_events"] = [held]
            path.write_text(json.dumps(book), encoding="utf-8")
            report = review_sales(load_evidence(panel, date.fromisoformat(meta["as_of"])).market(), path)
            self.assertEqual(report["chain"]["matched_sales"], 2)
            self.assertEqual(report["reasons"]["holding_clock"], 1)
            with self.assertRaises(FileExistsError):
                write_chain_demo(path, venue)


@unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to test the read-only sales review")
class PurchaseCheckAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_review_matches_cli_when_purchase_evidence_is_missing(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with TemporaryDirectory() as folder:
            args, original = _missing_purchase_inputs(Path(folder), "uk")
            expected = run(parser().parse_args(["review-sales", *args]))
            params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "stock_pick_lab", "serve", *args])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = [t for t in (await client.list_tools()).tools if t.name == "review_sales"]
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertEqual(tool.inputSchema["properties"], {})
                result = await client.call_tool(tool.name, {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent, expected)
                self.assertEqual(result.structuredContent["reasons"], {"purchase_missing": 5})
                self.assertFalse(result.structuredContent["trading_authority"])
            self.assertEqual(original, {p: p.read_bytes() for p in original})
