"""Synthetic restored ledgers and saved paper-entry ceilings."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import DEMO_MARKETS, write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.portfolio_risk import review_risk, write_risk_demo
from tests.test_evidence import fixture
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair


def _reserved(*pairs):
    book = _book(*pairs)
    book["proposal"]["reservation"] = {
        **_OTHER, "currency": "USD", "stop": 35,
        "max_exposure_bps": 7000, "marked": 1000, "cash": 940, "equity": 2000,
        "quantity": 10, "max_debit": 400, "recorded_at": stamp(-400),
    }
    return book


def _restore(*pairs):
    book = _reserved(*pairs)
    position = book["positions"][0]
    position.update(opened_at=stamp(-600), lot_id="private-lot")
    fill = {k: position[k] for k in ("ticker", "issuer", "quantity", "opened_at", "lot_id")}
    book["purchase_history"] = {
        "fills": [{**fill, "source": "proposal", "received_at": stamp(-590)}], "sales": []}
    return book


class RestoredRiskTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "risk.json"
        self.source = fixture(count=1)
        self.source["listings"].append({**self.source["listings"][0], **_OTHER})

    def review(self, book, prior=None):
        market = Evidence(_Manifest(self.source), SESSION, None).market()
        self.path.write_text(json.dumps(book), encoding="utf8")
        return review_risk(market, self.path, prior_risk_id=prior)

    def test_saved_and_current_exposure_and_costs_bind_on_each_feed(self):
        book = _reserved(_pair(-60), _pair(held=101))
        initial, later = self.review(book)["reviews"]
        self.assertEqual(initial["primary"]["exposure"], {
            "limit_bps": 7000, "marked": "1000", "ceiling": "1400", "remaining": "400"})
        self.assertEqual(later["secondary"]["exposure"]["remaining"], "397")
        # Ten shares before slippage and fees would fit exactly.
        self.assertEqual(initial["joint_quantity"], 9)
        self.assertIn("exposure", initial["secondary"]["proposal"]["next_lot_limits"])
        book["max_exposure_bps"] = 6000
        initial, later = self.review(book)["reviews"]
        self.assertEqual(initial["primary"]["limits"]["exposure"], "200")
        self.assertEqual(later["primary"]["limits"]["exposure"], "196")
        self.assertEqual(initial["joint_quantity"], 4)
        book["max_exposure_bps"] = 3000
        row = self.review(book)["reviews"][0]
        self.assertEqual(row["entry_check"], "below_lot")
        self.assertEqual(row["primary"]["limits"]["exposure"], "-400")

    def test_prior_debit_and_quantity_cannot_expand_with_new_room(self):
        book = _reserved()
        saved = book["proposal"]["reservation"]
        saved.update(quantity=5, max_debit=190)
        report = self.review(book)
        self.assertEqual(report["reviews"][0]["joint_quantity"], 4)
        self.assertIn("reservation_debit", report["reviews"][0]["primary"]["proposal"]["failed_limits"])
        saved.update(max_debit=400)
        self.assertEqual(self.review(book)["reviews"][0]["joint_quantity"], 5)
        with self.assertRaisesRegex(ValueError, "prior risk ID"):
            self.review(book, report["risk_id"])

    def test_quote_observed_before_reservation_cannot_renew_its_size(self):
        book = _reserved(_pair(-60), _pair())
        book["proposal"]["reservation"]["recorded_at"] = stamp(-60)
        earlier, later = self.review(book)["reviews"]
        self.assertIn("XNAS:NEW/reservation_quote_stale", earlier["proposal_reasons"])
        self.assertIsNone(earlier["joint_quantity"])
        self.assertEqual(earlier["primary"]["equity"], "2000")
        self.assertEqual(later["joint_quantity"], 9)

    def test_invalid_saved_capacity_withholds_entry_and_preserves_stops(self):
        for change in ({"max_exposure_bps": 8001}, {"max_exposure_bps": True}, {"cash": -1},
                       {"equity": 1939}, {"marked": 1001}, {"cash": 399}, {"max_debit": 400.01},
                       {"recorded_at": stamp(6)}, {"quantity": 1.25}, {"currency": "JPY"},
                       {"issuer": "CHANGED"}, {"ticker": "XNAS:OTHER"}, {"stop": 36}):
            with self.subTest(change=change):
                data = _reserved(_pair(held=96))
                data["proposal"]["reservation"].update(change)
                row = self.review(data)["reviews"][0]
                self.assertIn("XNAS:NEW/reservation_invalid", row["proposal_reasons"])
                self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
                self.assertIsNone(row["joint_quantity"])
                self.assertTrue(row["primary"]["positions"][0]["stop_reached"])

    def test_all_holdings_reduce_the_buying_ceiling(self):
        data = _reserved()
        other = {"ticker": "XNAS:SECOND", "issuer": "PARK"}
        self.source["listings"].append({**self.source["listings"][0], **other})
        held, = data["positions"]
        data["positions"].append(dict(held, **other, quantity=2))
        pair, = data["snapshots"]
        pair["listings"].append(other)
        for name in ("primary", "secondary"):
            pair[name]["quotes"].append(dict(pair[name]["quotes"][0], **other))
        data.update(cash=740, max_open_risk_bps=1500)
        first, = self.review(data)["reviews"]
        self.assertEqual(first["primary"]["exposure"]["marked"], "1200")
        self.assertEqual(first["primary"]["exposure"]["remaining"], "200")
        self.assertEqual(first["joint_quantity"], 4)

    def test_surviving_fill_without_any_open_positions_needs_a_matching_sale(self):
        data = _restore()
        data["positions"].clear()
        pair, = data["snapshots"]
        pair["listings"].pop(0)
        for side in ("primary", "secondary"):
            pair[side]["quotes"].pop(0)
        data["cash"] = 1940
        row, = self.review(data)["reviews"]
        self.assertIn("purchase_unmatched", row["reasons"])
        self.assertIsNone(row["joint_quantity"])
        journal = data["purchase_history"]
        sale = {k: v for k, v in journal["fills"][0].items() if k != "source"}
        journal["sales"] = [dict(sale, sold_at=stamp(-400), received_at=stamp(-395))]
        row, = self.review(data)["reviews"]
        self.assertEqual(row["purchase_reconciliation"]["status"], "consistent")
        self.assertEqual(row["primary"]["exposure"]["marked"], "0")
        self.assertEqual(row["joint_quantity"], 9)
        journal.update(fills=[], sales=[])
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_receipts_are_private_and_independent_sources_agree_at_exact_instant(self):
        data = _restore()
        fills = data["purchase_history"]["fills"]
        fills.extend([dict(fills[0], source="decision", opened_at="2025-W01-7T11:50:00.0000000-05:00"),
                      dict(fills[0], source="evaluation", opened_at="20250105T16:50:00Z")])
        report = self.review(data)
        row = report["reviews"][0]
        self.assertEqual(row["purchase_reconciliation"], {
            "status": "consistent", "receipts": 3, "purchases": 1, "holdings": 1, "sales": 0, "reasons": []})
        self.assertEqual(row["joint_quantity"], 9)
        self.assertNotIn("private-lot", json.dumps(report))
        self.assertNotIn("purchase_history", report["terms"])
        fills.pop()
        with self.assertRaisesRegex(ValueError, "prior risk ID"):
            self.review(data, report["risk_id"])

    def test_any_surviving_fill_prevents_release_when_the_account_is_missing_a_lot(self):
        for source in ("proposal", "decision", "evaluation"):
            with self.subTest(source=source):
                data = _restore(_pair(held=96))
                history = data["purchase_history"]
                history["fills"].append({**history["fills"][0], **_OTHER, "source": source, "lot_id": "second"})
                result = self.review(data)
                row = result["reviews"][0]
                self.assertIn("purchase_unmatched", row["reasons"])
                self.assertEqual(result["status"], "withheld")
                self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
                self.assertIsNone(row["primary"])
                self.assertIsNone(row["joint_quantity"])
                self.assertEqual(result["drawdown_history"]["primary"]["observations"], 0)

    def test_a_sale_releases_exactly_one_matching_purchase(self):
        data = _restore()
        journal = data["purchase_history"]
        prior = {**journal["fills"][0], **_OTHER, "lot_id": "old"}
        journal["fills"].append(prior)
        sale = {k: v for k, v in prior.items() if k != "source"}
        sale.update(sold_at=stamp(-500), received_at=stamp(-499))
        journal["sales"].append(sale)
        self.assertEqual(self.review(data)["status"], "clear")
        for change in ({"opened_at": stamp(-600, 1)}, {"opened_at": "2025-01-05T16:50:00.0000009Z"},
                       {"opened_at": "2025-01-05T16:50:00-00:00"}, {"quantity": 9}, {"lot_id": "private-lot"},
                       {"received_at": stamp(6)}, {"issuer": "OTHER"}, {"sold_at": stamp(-601)}):
            with self.subTest(change=change):
                journal["sales"] = [dict(sale, **change)]
                self.assertEqual(self.review(data)["status"], "withheld")
        journal["sales"] = [sale, sale.copy()]
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_copies_and_dispositions_must_agree(self):
        original = _restore()
        for mode in ("duplicate", "different", "orphan", "both", "extra", "retained"):
            with self.subTest(mode=mode):
                data = deepcopy(original)
                journal = data["purchase_history"]
                fill = journal["fills"][0]
                if mode == "duplicate":
                    journal["fills"].append(fill)
                elif mode == "different":
                    journal["fills"].append(dict(fill, source="decision", quantity=9))
                elif mode == "orphan":
                    journal["fills"].clear()
                elif mode == "both":
                    sale = {k: v for k, v in fill.items() if k != "source"}
                    journal["sales"].append(dict(sale, sold_at=stamp(-300), received_at=stamp(-200)))
                elif mode == "extra":
                    journal["fills"].append(dict(fill, lot_id="another"))
                else:
                    data["proposal"]["entry_history"] = {
                        "proposal_id": "check", "recovered_at": stamp(-100), "last_consumed_at": None,
                        "steps": [{**_OTHER, "proposal_id": "old", "kind": "fill", "accepted": True,
                                   "observed_at": stamp(-200), "id": "first"}], "decisions": []}
                self.assertEqual(self.review(data)["status"], "withheld")

    def test_regional_costs_whole_lots_and_carried_positions(self):
        for venue in DEMO_MARKETS:
            with self.subTest(venue=venue):
                evidence = self.path.with_name(venue + ".json")
                write_evidence_demo(evidence, venue)
                write_risk_demo(self.path.with_name(venue + "-risk.json"), venue, sizing=True)
                data = json.loads(self.path.with_name(venue + "-risk.json").read_bytes())
                market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
                opened = market.evidence._source.calendar[market.evidence.sessions[-2]].opening
                holding, = data["positions"]
                holding.update(lot_id="earlier", carried_from=opened.isoformat())
                data["purchase_history"] = {"fills": [{
                    **{k: holding[k] for k in ("ticker", "issuer", "quantity", "lot_id")}, "source": "decision",
                    "opened_at": opened.isoformat(), "received_at": (opened + timedelta(seconds=1)).isoformat(),
                }], "sales": []}
                data["proposal"]["reservation"] = {
                    **{k: data["proposal"][k] for k in ("ticker", "issuer", "stop")}, "currency": data["currency"],
                    "max_exposure_bps": 7000, "cash": 10000, "equity": 20000, "marked": 10000, "quantity": 200,
                    "max_debit": 4000, "recorded_at": (opened + timedelta(seconds=5)).isoformat()}
                self.path.write_text(json.dumps(data), encoding="utf8")
                result = review_risk(market, self.path)
                first = result["reviews"][0]
                self.assertEqual(first["purchase_reconciliation"]["status"], "consistent")
                quantity = first["joint_quantity"]
                self.assertEqual(quantity % market.evidence.lots[data["proposal"]["ticker"]], 0)
                self.assertEqual(quantity == 0, venue == "japan")
                for key in ("primary", "secondary"):
                    side = first[key]
                    self.assertEqual(side["exposure"]["remaining"], "4000")
                    if side["proposal"]["sized"]:
                        self.assertLessEqual(Decimal(side["proposal"]["sized"]["cash_required"]), 4000)
