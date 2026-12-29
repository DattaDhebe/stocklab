"""Fictional paper books in which a holding and its original cash survive together."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import DEMO_MARKETS, write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.portfolio_risk import review_risk, write_risk_demo
from tests.test_evidence import fixture
from tests.test_holding_receipts import _restore
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _pair


def _funded(*pairs):
    data = _restore(*pairs)
    data["purchase_history"]["fills"][0]["cash_before"] = 1952
    return data


def _other_sale(data, sold=-200, gross=1012):
    journal = data["purchase_history"]
    item = {**_OTHER, "lot_id": "old-lot", "quantity": 5, "opened_at": stamp(-1200)}
    journal["fills"].append({**item, "received_at": stamp(-1199), "source": "evaluation"})
    sale = {**item, "sold_at": stamp(sold), "received_at": stamp(sold + 1), "gross_proceeds": gross}
    journal["sales"].append(sale)
    return sale


class RestoredCashTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "book.json"
        source = fixture(count=1)
        source["listings"].append({**source["listings"][0], **_OTHER})
        self.market = Evidence(_Manifest(source), SESSION, None).market()

    def review(self, data, prior=None):
        raw = (json.dumps(data) if isinstance(data, dict) else data).encode()
        self.path.write_bytes(raw)
        result = review_risk(self.market, self.path, prior_risk_id=prior)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertNotIn("private-lot", json.dumps(result))
        self.assertNotIn("cash_before", json.dumps(result))
        return result

    def blocked(self, data, reason):
        report = self.review(data)
        self.assertEqual(report["status"], "withheld")
        self.assertEqual(report["drawdown_history"]["primary"]["observations"], 0)
        for row in report["reviews"]:
            self.assertIn(reason, row["purchase_reconciliation"]["reasons"])
            self.assertIn(reason, row["reasons"])
            self.assertIsNone(row["joint_quantity"])
            self.assertIsNone(row["primary"])
            self.assertIsNone(row["secondary"])
        return report

    def test_actual_debit_includes_entry_fee_and_survives_a_restart(self):
        data = _funded(_pair(-30, held=96))
        data["cash"] = 1952
        initial = self.blocked(data, "cash_debit_shortfall")
        self.assertEqual(initial["reviews"][0]["unresolved_holdings"], ["XNAS:007.A"])
        data["snapshots"].append(_pair())
        later = self.review(data, initial["risk_id"])
        self.assertEqual(later["reviews"][0], initial["reviews"][0])
        self.assertIsNone(later["reviews"][-1]["joint_quantity"])
        data["cash"] = 942
        self.blocked(data, "cash_debit_shortfall")
        data["cash"] = 940
        self.assertEqual(self.review(data)["status"], "clear")

    def test_exact_amount_and_receipt_digest(self):
        data = _funded()
        saved = self.review(data)
        self.assertEqual(saved["reviews"][0]["joint_quantity"], 9)
        self.blocked(json.dumps(data).replace('"cash": 940, "unpaid_income"',
                                             '"cash": 940.0000000000000000001, "unpaid_income"'),
                     "cash_debit_shortfall")
        data["purchase_history"]["fills"][0]["cash_before"] = 1953
        with self.assertRaisesRegex(ValueError, "prior risk ID"):
            self.review(data, saved["risk_id"])

    def test_surviving_receipts_can_recover_a_lost_balance_once(self):
        for source in ("decision", "evaluation", "step", "archive"):
            with self.subTest(source=source):
                data = _funded()
                fills = data["purchase_history"]["fills"]
                fills.append(dict(fills[0], source=source, entry_debit=1012,
                                  opened_at="2025-W01-7T11:50:00-05:00"))
                fills[0]["cash_before"] = None
                self.assertEqual(self.review(data)["status"], "clear")
                data["cash"] = 1952
                self.blocked(data, "cash_debit_shortfall")
                fills[0]["cash_before"] = 3000
                self.blocked(data, "cash_receipt_conflict")

    def test_original_quantity_and_costs_must_agree_in_current_share_units(self):
        data = _funded()
        position, = data["positions"]
        position.update(quantity=20, entry=50.5)
        receipt = data["purchase_history"]["fills"][0]
        receipt.update(quantity=20, entry_debit=1012)
        self.assertEqual(self.review(data)["reviews"][0]["purchase_reconciliation"]["status"], "consistent")
        receipt["entry_debit"] = 1010
        self.blocked(data, "cash_receipt_conflict")
        receipt["quantity"] = 10
        self.blocked(data, "purchase_conflict")

    def test_all_fills_after_a_balance_reduce_the_upper_bound(self):
        data = _funded()
        _other_sale(data, sold=-900, gross=1000)
        first = data["purchase_history"]["fills"][1]
        first.update(cash_before=2000, entry_debit=1050)
        self.blocked(data, "cash_debit_shortfall")
        first["entry_debit"] = 1048
        self.assertEqual(self.review(data)["status"], "clear")
        # A later purchase can conceal the earlier shortfall even with low final cash.
        data["cash"] = 930
        first["entry_debit"] = 1050
        self.blocked(data, "cash_debit_shortfall")

    def test_credit_received_after_an_unaffordable_purchase_cannot_fund_it(self):
        data = _funded()
        _other_sale(data, gross=2000)
        earlier, later = reversed(data["purchase_history"]["fills"])
        earlier.update(cash_before=1100, entry_debit=1050)
        del later["cash_before"]
        self.blocked(data, "cash_debit_shortfall")

    def test_disputed_cash_and_an_unrelated_missing_quote_do_not_hide_a_stop(self):
        data = _funded(_pair(held=96))
        data["cash"] = 1952
        data.pop("proposal")
        data["positions"].append({
            **_OTHER, "lot_id": "peer", "quantity": 1, "entry": 42, "entry_cost": 1,
            "stop": 35, "opened_at": stamp(-610),
        })
        data["purchase_history"]["fills"].append({
            **_OTHER, "lot_id": "peer", "quantity": 1, "opened_at": stamp(-610),
            "received_at": stamp(-609), "source": "decision",
        })
        data["snapshots"][0]["secondary"]["quotes"].pop()
        row = self.blocked(data, "cash_debit_shortfall")["reviews"][0]
        self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
        data["snapshots"][0]["secondary"]["quotes"][0]["price"] = 105
        row = self.blocked(data, "cash_debit_shortfall")["reviews"][0]
        self.assertEqual(row["unresolved_holdings"], [])

    def test_two_same_time_purchases_cannot_use_each_others_original_marks(self):
        data = _funded()
        data["unpaid_income"] = 0
        _other_sale(data, gross=10)
        history = data["purchase_history"]
        fill, peer = history["fills"]
        peer.update(opened_at=fill["opened_at"], received_at=fill["received_at"], entry_debit=201)
        history["sales"][0]["opened_at"] = fill["opened_at"]
        del fill["cash_before"]
        fill.update(source="evaluation", equity_check={
            "approved": True, "quantity": 10, "loss_equity": 1952, "sizing_equity": 1952,
            "marked": 0, "prices": {},
        })
        self.blocked(data, "cash_evidence_missing")
        fill["cash_before"] = 1952
        self.assertEqual(self.review(data)["status"], "clear")
        history["fills"].reverse()
        self.assertEqual(self.review(data)["status"], "clear")

    def test_prior_sale_does_not_restore_a_later_debit_or_pay_for_a_later_purchase(self):
        data = _funded()
        data["cash"] = 1952
        sale = _other_sale(data, sold=-601)
        self.blocked(data, "cash_debit_shortfall")
        sale.update(sold_at=stamp(-600), received_at=stamp(-599))
        self.assertEqual(self.review(data)["status"], "clear")
        sale["gross_proceeds"] = 1011.99
        self.blocked(data, "cash_debit_shortfall")
        del sale["gross_proceeds"]
        self.blocked(data, "cash_evidence_missing")

    def test_settled_income_can_restore_cash_but_pending_or_earlier_income_cannot(self):
        data = _funded()
        data["cash"] += 15
        dividend = {"id": "income1", "amount": 15, "settled_at": None, "received_at": stamp(-500)}
        data["purchase_history"]["dividends"] = [dividend]
        self.blocked(data, "cash_debit_shortfall")
        dividend["settled_at"] = stamp(-601)
        self.blocked(data, "cash_debit_shortfall")
        dividend["settled_at"] = stamp(-600)
        self.assertEqual(self.review(data)["status"], "clear")
        data["purchase_history"]["dividends"].append(dividend)
        self.blocked(data, "cash_receipt_invalid")

    def test_invalid_amounts_clocks_and_duplicates_do_not_release_cash(self):
        for change in ({"amount": False}, {"amount": "100"}, {"amount": -3}, {"received_at": stamp(6)},
                       {"settled_at": stamp(-300)}, {"settled_at": "2025-01-05T16:50:00-00:00"}):
            with self.subTest(change=change):
                data = _funded()
                data["purchase_history"]["dividends"] = [dict(
                    {"id": "d", "amount": 100, "settled_at": stamp(-600), "received_at": stamp(-598)}, **change)]
                self.blocked(data, "cash_receipt_invalid")
        for value in (True, -1, "940", {"decimal": "940"}, 10**31):
            with self.subTest(value=value):
                data = _funded()
                data["purchase_history"]["fills"][0]["cash_before"] = value
                self.blocked(data, "cash_receipt_invalid")

    def test_protective_sale_does_not_clear_a_preexisting_balance_dispute(self):
        data = _funded()
        position = data["positions"].pop()
        pair, = data["snapshots"]
        pair["listings"].pop(0)
        for side in ("primary", "secondary"):
            pair[side]["quotes"].pop(0)
        journal = data["purchase_history"]
        journal["fills"][0]["entry_debit"] = 1012
        journal["sales"] = [{**{k: position[k] for k in ("ticker", "issuer", "lot_id", "quantity", "opened_at")},
                             "sold_at": stamp(-200), "received_at": stamp(-190), "gross_proceeds": 1000}]
        data["cash"] = 2952
        self.blocked(data, "cash_debit_shortfall")
        data["cash"] = 1940
        self.assertEqual(self.review(data)["status"], "clear")
        journal["cash_disputed"] = True
        self.blocked(data, "cash_dispute_retained")
        journal["cash_disputed"] = 0
        self.blocked(data, "cash_receipt_invalid")
        del journal["cash_disputed"], journal["fills"][0]["entry_debit"]
        self.blocked(data, "cash_evidence_missing")

    def test_equity_checks_must_use_matching_prior_marks_and_pre_purchase_quantities(self):
        data = _funded()
        data["unpaid_income"] = 0
        _other_sale(data, gross=10)
        fill = data["purchase_history"]["fills"][0]
        del fill["cash_before"]
        marks = {"approved": True, "quantity": 10, "loss_equity": 2252, "sizing_equity": 2252,
                 "marked": 300, "prices": {"old-lot": 60}}
        fill.update(source="evaluation", equity_check=marks)
        self.assertEqual(self.review(data)["status"], "clear")
        data["cash"] = 1952
        self.blocked(data, "cash_debit_shortfall")
        for change in ({"approved": 1}, {"quantity": 11}, {"loss_equity": 2253}, {"marked": 299},
                       {"prices": {}}, {"prices": {"new-lot": 60}}, {"prices": {"old-lot": 62}}):
            with self.subTest(change=change):
                fill["equity_check"] = dict(marks, **change)
                self.blocked(data, "cash_receipt_invalid")
        fill["equity_check"] = marks
        data["unpaid_income"] = 1
        self.blocked(data, "cash_evidence_missing")
        data["unpaid_income"] = 0
        data["purchase_history"]["dividends"] = [
            {"id": "d", "amount": 1, "settled_at": stamp(-900), "received_at": stamp(-899)}]
        self.blocked(data, "cash_evidence_missing")
        fill["cash_before"] = 1952
        self.blocked(data, "cash_debit_shortfall")

    def test_current_unit_scale_and_paid_entry_cost_apply_in_each_region(self):
        for venue in DEMO_MARKETS:
            with self.subTest(venue=venue):
                evidence = self.path.with_name(venue + "-market.json")
                write_evidence_demo(evidence, venue)
                output = self.path.with_name(venue + "-risk.json")
                write_risk_demo(output, venue, sizing=True)
                data = json.loads(output.read_bytes())
                self.market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
                opened = self.market.evidence._source.calendar[self.market.evidence.sessions[-2]].opening
                position, = data["positions"]
                position.update(lot_id="previous", carried_from=opened.isoformat())
                receipt = {k: position[k] for k in ("ticker", "issuer", "lot_id", "quantity")}
                receipt.update(opened_at=opened.isoformat(), received_at=(opened + timedelta(seconds=1)).isoformat(),
                               source="decision", cash_before=20102)
                data["purchase_history"] = {"fills": [receipt], "sales": []}
                self.assertEqual(self.review(data)["status"], "clear")
                data["cash"] += 1
                self.blocked(data, "cash_debit_shortfall")
