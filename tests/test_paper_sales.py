"""The exact receipt, disclosure clock and share units determine a paper outcome."""

import json
import unittest
from decimal import Decimal, Inexact, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from tests.test_evidence import fixture


class PaperSalesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.panel = self.root / "evidence.json"
        self.sales = self.root / "sales.json"
        self.data = fixture(count=9)
        self.sessions = self.data["sessions"]
        for bar in self.data["bars"]:
            bar.update(low=90, high=121)
        self.entry = self.fill("buy", 1, "100", "0.1")
        self.exit = self.fill("sell", 3, "100.3", "0.2")
        self.lot = {"id": "one", "ticker": "XNAS:007.A", "issuer": "CITY", "entry": self.entry, "exit": self.exit}
        self.book = {k: self.data[k] for k in ("source_id", "calendar_id", "exchange", "currency", "unit_scale")}
        self.book.update(format=1, kind="paper_sales", synthetic=True, lots=[self.lot])
        self.cli = parser()

    def fill(self, code, i, price, fee, shares=1):
        return {"id": code, "filled_at": self.sessions[i]["open"], "received_at": self.sessions[i]["close"],
                "price": price, "fee": fee, "quantity": shares}

    def invoke(self, *args):
        return run(self.cli.parse_args([str(a) for a in args]))

    def audit(self, *args, day=-1):
        self.sales.write_text(json.dumps(self.book))
        self.panel.write_text(json.dumps(self.data))
        return self.invoke("review-sales", "--evidence", self.panel, "--paper-sales", self.sales, "--as-of",
                           self.sessions[day]["date"], *args)

    def test_unrounded_pnl_flat_and_exact_minor_increments(self):
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            report = self.audit()
            row, = report["details"]
            labels = row["sale_labels"]
            self.assertFalse(report["verified_accuracy"] or report["automatic_promotion"] or report["trading_authority"])
            self.assertEqual(report["price"]["breakeven"], 1)
            self.assertTrue(labels["price_rise"])
            self.assertEqual(labels["economic"]["result"], "breakeven")
            self.assertEqual(labels["price"]["net_pnl"], "0")
            self.exit["fee"] = "0.20000000000000000001"
            after = self.audit()
            self.assertEqual(after["economic"]["losses"], 1)
            self.assertNotEqual(after["review_id"], report["review_id"])
            self.exit["fee"] = "0.19999999999999999999"
            self.assertEqual(self.audit()["economic"]["wins"], 1)

    def test_old_binary_sign_only_and_wrong_claim_retained_unscored(self):
        self.exit["reported_price_pnl"] = str(100.3 - 100 - .1 - .2)
        before = json.dumps(self.book)
        report = self.audit()
        self.assertEqual(report["details"][0]["reconciliation"], "legacy_binary64")
        self.assertEqual(report["price"]["wins"], 0)
        self.assertEqual(self.sales.read_text(), before)
        for claim in ("0.00000001", "-0.00000001", "200"):
            self.exit["reported_price_pnl"] = claim
            report = self.audit()
            self.assertEqual(report["details"][0]["reason"], "price_pnl_conflict")
            self.assertIsNone(report["details"][0]["sale_labels"])
            self.assertEqual(report["price"]["completed"], 0)

    def test_revisions_after_a_cutoff_do_not_reveal_hidden_sales(self):
        first = self.audit(day=2)
        self.assertEqual(first["states"], {"open": 1})
        self.exit["price"] = "107"
        self.exit["reported_price_pnl"] = "6.7"
        self.assertEqual(self.audit(day=2), first)
        self.assertEqual(self.audit()["details"][0]["reconciliation"], "exact")
        self.assertEqual(self.audit(day=0)["visible_lots"], 0)

    def test_observed_sale_before_purchase_receipt_cannot_disappear(self):
        self.entry["received_at"] = self.sessions[5]["close"]
        self.assertEqual(self.audit(day=2)["visible_lots"], 0)
        for day in (4, 8):
            with self.assertRaisesRegex(ValueError, "order reversed"):
                self.audit(day=day)

    def test_ticker_reuse_after_sale_preserves_original_loss(self):
        self.exit["price"] = "99"
        self.data["listings"][0]["through"] = self.sessions[4]["date"]
        self.data["listings"].append({"ticker": self.lot["ticker"], "issuer": "NEW",
                                      "known_at": self.sessions[5]["open"], "from": self.sessions[5]["date"],
                                      "sector": "food", "eligible": True})
        for bar in self.data["bars"]:
            if bar["ticker"] == self.lot["ticker"] and bar["date"] >= self.sessions[5]["date"]:
                bar["issuer"] = "NEW"
        first = self.audit(day=4)
        self.assertEqual(first["economic"]["losses"], 1)
        self.assertEqual(first["economic"], self.audit()["economic"])
        self.data["listings"][1]["from"] = self.sessions[3]["date"]
        self.assertEqual(self.audit()["details"][0]["reason"], "issuer_unknown")

    def test_income_can_reverse_the_result_only_after_review(self):
        self.exit["price"] = "99"
        self.data["actions"] = [{"ticker": self.lot["ticker"], "issuer": "CITY", "kind": "dividend",
                                 "amount": 2, "known_at": self.sessions[1]["close"], "ex_date": self.sessions[2]["date"],
                                 "pay_date": self.sessions[5]["date"], "settled_at": self.sessions[5]["open"],
                                 "settlement_reviewed_at": self.sessions[6]["close"]}]
        for i in (3, 5):
            pending = self.audit(day=i)
            self.assertEqual(pending["price"]["losses"], 1)
            self.assertIsNone(pending["details"][0]["sale_labels"]["economic"])
            self.assertEqual(pending["states"], {"pending_income": 1})
            self.assertIsNone(pending["economic"]["win_rate_pct"])
        result = self.audit(day=6)
        self.assertEqual(result["price"]["losses"], 1)
        self.assertEqual(result["economic"]["wins"], 1)
        self.assertEqual(result["details"][0]["sale_labels"]["economic"]["net_pnl"], "0.7")
        self.data["actions"][0]["ex_date"] = self.sessions[1]["date"]
        self.data["actions"][0]["known_at"] = self.sessions[0]["close"]
        self.assertEqual(self.audit()["economic"]["losses"], 1)

    def test_split_preserves_value_and_correct_shares(self):
        self.data["actions"] = [{"ticker": self.lot["ticker"], "issuer": "CITY", "kind": "split",
                                 "known_at": self.sessions[1]["close"], "ex_date": self.sessions[2]["date"],
                                 "numerator": 2, "denominator": 1}]
        for bar in self.data["bars"]:
            if bar["date"] >= self.sessions[2]["date"]:
                for key in ("open", "high", "low", "close"):
                    bar[key] /= 2
        self.exit["price"] = "50.15"
        self.assertEqual(self.audit()["details"][0]["reason"], "share_mismatch")
        self.exit.update(quantity=2, reported_price_pnl="0")
        result = self.audit()
        self.assertEqual(result["economic"]["breakeven"], 1)
        self.assertTrue(result["details"][0]["sale_labels"]["price_rise"])

    def test_conflicts_calendar_wrong_identity_or_outside_daily_range(self):
        self.lot["issuer"] = "OTHER"
        self.assertEqual(self.audit()["details"][0]["reason"], "issuer_unknown")
        self.lot["issuer"] = "CITY"
        self.exit["price"] = "210"
        self.assertEqual(self.audit()["details"][0]["reason"], "outside_bar")
        self.exit["price"] = "101"
        del self.sessions[2]["actions_reviewed_at"]
        self.assertEqual(self.audit()["details"][0]["reason"], "actions_unknown")

    def test_duplicate_receipt_cannot_inflate_denominators(self):
        self.book["lots"].append({**self.lot, "id": "two"})
        with self.assertRaisesRegex(ValueError, "uplicate"):
            self.audit()
        self.book["lots"][1] = {"id": "two", "ticker": "XNAS:007.A", "issuer": "CITY",
                                "entry": self.fill("new-buy", 1, "101", ".1"), "exit": None}
        with self.assertRaises(ValueError):
            self.audit()
        self.book["lots"][1]["entry"]["fee"] = "0.1"
        small = self.audit("--sales-limit", "0")
        full = self.audit()
        self.assertFalse(small["details"])
        self.assertEqual(full["review_id"], small["review_id"])
        self.assertEqual(full["states"], {"open": 1, "completed": 1})
        self.assertEqual(small["visible_lots"], 2)
        self.assertEqual(full["economic"]["completed"], 1)
        self.assertEqual(full["economic"]["net_pnl"], "0")

    def test_invalid_units_amounts_and_timing(self):
        for item, key, value in ((self.book, "unit_scale", .01), (self.book, "format", True),
                                 (self.book, "currency", "CAD"), (self.book, "kind", "live"),
                                 (self.exit, "price", 99.), (self.exit, "quantity", True),
                                 (self.exit, "fee", "NaN"), (self.exit, "fee", "-1"),
                                 (self.exit, "received_at", self.sessions[0]["open"]),
                                 (self.exit, "filled_at", self.entry["filled_at"])):
            original = item[key]
            item[key] = value
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                self.audit()
            item[key] = original
        with self.assertRaisesRegex(ValueError, "0 to 100"):
            self.audit("--sales-limit", "101")
        with self.assertRaisesRegex(ValueError, "--paper-sales"):
            self.invoke("serve", "--evidence", self.panel, "--as-of", self.sessions[-1]["date"], "--sales-limit", "0")

    def test_international_demos_preserve_one_rising_breakeven_sale(self):
        for venue in ("japan", "india", "us", "uk"):
            with self.subTest(venue=venue):
                prices = self.root / (venue + ".json")
                records = self.root / (venue + ".lots.json")
                for kind, dest in (("sales", records), ("evidence", prices)):
                    self.invoke("demo", "--market", venue, "--format", kind, "--output", dest)
                r = self.invoke("review-sales", "--paper-sales", records, "--evidence", prices, "--as-of", "2025-12-31")
                self.assertTrue(r["synthetic"])
                self.assertEqual(r["price"]["breakeven"], 1)
                self.assertEqual(r["price"]["wins"], 1)
                self.assertEqual(r["price"]["losses"], 1)
                self.assertEqual(r["states"], {"open": 1, "completed": 3})
                self.assertEqual(sum(d["sale_labels"]["price_rise"] for d in r["details"] if d["sale_labels"]), 3)
                self.assertTrue(Decimal(r["economic"]["net_pnl"]).is_finite())
