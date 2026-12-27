"""A simulated sale must trace to a unique original pick in the same venue."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.paper_sales import review_sales
from stock_pick_lab.picks import pick_stocks
from tests import test_forecasts
from tests.test_forecast_calendar import market


class ForecastSaleTests(unittest.TestCase):
    def setUp(self):
        case = test_forecasts.ForecastTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case = case
        self.sales = case.root / "sales.json"
        self.market = case.view(259)
        record = case.reserve(253)
        self.history = load_forecast_history(self.market, case.book, case.study_id)
        session = case.data["sessions"][254]
        ticker = "XNAS:007.A"
        price = next(r["open"] for r in case.data["bars"] if r["ticker"] == ticker and r["date"] == session["date"])
        entry = {"id": "buy", "filled_at": session["open"], "received_at": session["open"],
                 "price": str(price), "quantity": 1, "fee": "0"}
        sale = {**entry, "id": "sell", "filled_at": session["close"], "received_at": session["close"],
                "price": "125.5"}
        self.lot = {"id": "position", "ticker": ticker, "issuer": "CITY", "entry": entry, "exit": sale}
        self.start = datetime.fromisoformat(record["recorded_utc"])
        decision = (self.start + timedelta(seconds=300)).isoformat()
        self.link = {"lot_id": "position", "entry_id": "buy", "signal_date": record["date"],
                     "reservation_id": record["reservation_id"], "ticker": ticker, "issuer": "CITY",
                     "quantity": 1, "requested_at": self.start.isoformat(), "decided_at": decision,
                     "received_at": decision, "accepted": True, "expires_at": session["close"]}
        self.data = {k: case.data[k] for k in ("source_id", "calendar_id", "exchange", "currency", "unit_scale")}
        self.data.update(format=2, kind="paper_sales", synthetic=True, lots=[self.lot],
                         study_id=case.study_id, decisions=[self.link])

    def audit(self, *, detail_limit=20):
        self.sales.write_text(json.dumps(self.data))
        return review_sales(self.market, self.sales, history=self.history, detail_limit=detail_limit)

    def withheld(self, reason):
        report = self.audit()
        self.assertEqual(report["states"], {"unavailable": 1})
        for basis in ("price", "economic"):
            self.assertEqual(report[basis]["completed"], 0)
            self.assertEqual(report[basis]["without_result"], 1)
            self.assertIsNone(report[basis]["net_pnl"])
        row, = report["details"]
        self.assertEqual(row["reason"], reason)
        self.assertIsNone(row["sale_labels"])
        self.assertNotIn("entry_quantity", row)
        self.assertIsNone(row["forecast"])
        self.assertEqual(report["decisions"]["disputed_lots"], 1)

    def test_exact_clock_original_score_and_unreported_signals(self):
        initial = self.audit()
        self.assertEqual(initial["version"], 2)
        decisions = initial["decisions"]
        self.assertEqual(decisions["linked_lots"], 1)
        self.assertEqual(decisions["recorded_calls"], 1)
        self.assertEqual(decisions["calls_without_lot"], 0)
        self.assertEqual(decisions["missing_signals"], 1)
        self.assertEqual(initial["economic"]["wins"], 1)
        item = initial["details"][0]["forecast"]
        self.assertEqual(item["probability"], .75)
        self.assertEqual(item["rank"], 1)
        self.assertEqual(item["reservation_id"], self.link["reservation_id"])
        self.assertEqual(item["signal_date"], self.link["signal_date"])
        self.assertFalse(initial["verified_accuracy"] or initial["trading_authority"] or initial["verified_forward"])
        self.assertEqual(initial["review_id"], self.audit(detail_limit=0)["review_id"])
        self.data.update(lots=[])
        empty = self.audit()
        self.assertEqual(empty["decisions"]["calls_without_lot"], 1)
        self.assertEqual(empty["decisions"]["unmatched_receipts"], 1)
        self.assertIsNone(empty["economic"]["win_rate_pct"])

    def test_request_precision_and_order_are_checked_again_on_every_read(self):
        instant = self.start + timedelta(seconds=300, microseconds=1)
        opening = self.lot["entry"]["filled_at"]
        for key, value, reason in (
                ("decided_at", instant.isoformat(), "decision_clock"),
                ("requested_at", (self.start - timedelta(microseconds=1)).isoformat(), "decision_clock"),
                ("decided_at", "2025-12-24T21:05:00+00:60", "decision_clock"),
                ("requested_at", self.start.isoformat(timespec="microseconds")[:-6] + "001Z", "decision_clock"),
                ("received_at", opening, "decision_clock"), ("expires_at", opening, "decision_clock"),
                ("accepted", 1, "decision_rejected"), ("accepted", False, "decision_rejected"),
                ("quantity", True, "decision_mismatch"), ("quantity", 2, "decision_mismatch"),
                ("issuer", "OTHER", "decision_mismatch"), ("ticker", "XNAS:OTHER", "decision_mismatch"),
                ("signal_date", str(self.case.days[252]), "decision_mismatch"),
                ("reservation_id", "0" * 64, "reservation_mismatch")):
            with self.subTest(key=key, value=value):
                saved = self.link.copy()
                self.link[key] = value
                if key == "decided_at":
                    self.link["received_at"] = instant.isoformat()
                self.withheld(reason)
                self.link.update(saved)
        self.link["requested_at"] = self.start.isoformat(timespec="microseconds")[:-6] + "000Z"
        self.link["decided_at"] = (self.start + timedelta(seconds=300)).astimezone(
            datetime.fromisoformat(opening).tzinfo).isoformat()
        self.assertEqual(self.audit()["economic"]["wins"], 1)

    def test_ambiguous_or_missing_decisions_withhold_the_whole_lot(self):
        before = self.audit()
        for field in ("entry_id", "lot_id"):
            with self.subTest(field=field):
                duplicate = {**self.link, field: "other", "accepted": False}
                self.data["decisions"] = [self.link, duplicate]
                self.withheld("ambiguous_decision")
                self.data["decisions"].reverse()
                self.withheld("ambiguous_decision")
                duplicate["received_at"] = self.case.data["sessions"][260]["decision"]
                self.assertEqual(self.audit(), before)
        self.data["decisions"] = []
        self.withheld("missing_decision")
        self.data["decisions"] = [{**self.link, "received_at": self.case.data["sessions"][260]["decision"]}]
        self.withheld("missing_decision")

    def test_two_lots_cannot_claim_one_forecast(self):
        another = deepcopy(self.lot)
        another["id"] = "other"
        another["entry"]["id"] = "other_buy"
        another["exit"]["id"] = "other_sell"
        self.data["lots"].append(another)
        self.data["decisions"].append({**self.link, "lot_id": "other", "entry_id": "other_buy"})
        result = self.audit()
        self.assertEqual(result["reasons"], {"duplicate_call": 2})
        self.assertEqual(result["decisions"]["linked_lots"], 0)
        self.assertEqual(result["price"]["without_result"], 2)

    def test_another_accepted_receipt_cannot_reuse_a_call_under_new_ids(self):
        other = {**self.link, "lot_id": "unreported", "entry_id": "outside"}
        self.data["decisions"].append(other)
        self.withheld("duplicate_call")
        other["accepted"] = False
        self.assertEqual(self.audit()["economic"]["wins"], 1)

    def test_explicit_forecast_review_cannot_silently_use_an_unlinked_book(self):
        self.data["format"] = 1
        del self.data["study_id"], self.data["decisions"]
        with self.assertRaisesRegex(ValueError, "version 2"):
            self.audit()

    def test_cached_receipts_cannot_cover_a_revised_prospective_calendar(self):
        case = self.case
        self.history = load_forecast_history(case.view(254), case.book, case.study_id)
        sessions = case.data["sessions"]
        sessions[255].update(calendar_known_at=sessions[253]["open"], calendar_expires_at=sessions[255]["decision"])
        self.market = market(case.data, 254)
        with self.assertRaisesRegex(ValueError, "calendar"):
            self.audit()

    def test_filter_previous_and_current_calls_without_assuming_a_missing_score(self):
        case = self.case
        ticker = self.lot["ticker"]
        with self.assertRaisesRegex(ValueError, "forecast"):
            pick_stocks(self.market, call_filter="called")
        with self.assertRaises(ValueError):
            pick_stocks(self.market, history=self.history, call_filter="invalid")
        view = case.view(253)
        history = load_forecast_history(view, case.book, case.study_id)
        first, = pick_stocks(view, history=history, call_filter="called")["matches"]
        self.assertEqual(first["ticker"], ticker)
        self.assertIsNone(first["call_change"])
        self.assertEqual(first["current"]["forecast"]["recorded_utc"], self.start.isoformat())
        self.assertEqual(first["current"]["forecast"]["call_rank"], 1)
        self.assertEqual(pick_stocks(view, history=history, call_filter="added")["matched"], 0)
        view = case.view(258)
        missing = load_forecast_history(view, case.book, case.study_id)
        self.assertEqual(pick_stocks(view, history=missing, call_filter="removed")["matched"], 0)
        case.reserve(258, .49)
        history = load_forecast_history(view, case.book, case.study_id)
        lost, = pick_stocks(view, history=history, call_filter="removed", basis="forecast")["matches"]
        self.assertEqual(lost["call_change"], "removed")
        self.assertEqual(lost["previous"]["forecast"]["call_rank"], 1)
        self.assertIsNone(lost["current"]["forecast"]["call_rank"])
        self.assertEqual(pick_stocks(view, history=history, call_filter="called")["matched"], 0)

    def test_never_substitute_another_score_or_forecast_book(self):
        self.audit()
        with self.assertRaisesRegex(ValueError, "forecast"):
            review_sales(self.market, self.sales)
        self.data["study_id"] = "1" * 64
        with self.assertRaisesRegex(ValueError, "study"):
            self.audit()
        self.data["study_id"] = self.case.study_id
        other = test_forecasts.ForecastTests()
        other.setUp()
        self.addCleanup(other.doCleanups)
        self.link["reservation_id"] = other.reserve(253, .49)["reservation_id"]
        self.withheld("reservation_mismatch")
        self.history = load_forecast_history(self.market, other.book, other.study_id)
        self.withheld("not_called")
        self.assertEqual(self.audit()["decisions"]["recorded_calls"], 0)

    def test_added_and_retained_require_two_records_for_the_same_issuer(self):
        for previous, expected in ((.49, "added"), (.50, "retained"), (None, "added")):
            with self.subTest(previous=previous):
                case = test_forecasts.ForecastTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                case.reserve(253, previous)
                case.reserve(258, .5)
                view = case.view(258)
                history = load_forecast_history(view, case.book, case.study_id)
                row, = pick_stocks(view, history=history, call_filter=expected)["matches"]
                self.assertEqual(row["call_change"], expected)
                self.assertEqual(row["current"]["forecast"]["call_rank"], 1)
                self.assertEqual(row["previous"]["forecast"]["probability"], previous)
                self.assertEqual(pick_stocks(view, history=history, call_filter=expected,
                                             compare_sessions=1)["matched"], 0)

    def test_entry_requires_the_immediately_preceding_signal(self):
        entry = self.lot["entry"]
        session = self.case.data["sessions"][255]
        entry.update(filled_at=session["open"], received_at=session["open"])
        self.link["expires_at"] = session["close"]
        self.lot["exit"] = None
        self.withheld("decision_mismatch")
        self.link["signal_date"] = str(self.case.days[254])
        self.withheld("missing_forecast")

    def test_no_downgrade_and_invalid_receipt_inventory(self):
        self.data["format"] = 1
        with self.assertRaises(ValueError):
            self.audit()
        self.data["format"] = 2
        self.link["received_at"] = "2025-12-24T21:05:00.000000001Z"
        with self.assertRaises(ValueError):
            self.audit()

    def test_demo_runs_on_each_venue_with_a_closed_and_an_open_link(self):
        cli = parser()
        for venue in ("us", "uk", "india", "japan"):
            with self.subTest(venue=venue):
                info = run(cli.parse_args(["demo", "--format", "forecast-sales", "--market", venue,
                                           "--output", str(self.case.root / venue)]))
                args = ["review-sales", "--evidence", info["evidence"], "--as-of", info["as_of"],
                        "--selector", info["selector"], "--paper-sales", info["paper_sales"],
                        "--book", info["book"], "--study-id", info["study_id"]]
                original = Path(info["paper_sales"]).read_bytes()
                report = run(cli.parse_args(args))
                self.assertEqual(report["states"], {"completed": 1, "unavailable": 2, "open": 1})
                self.assertEqual(report["reasons"], {"ambiguous_decision": 1, "decision_clock": 1,
                                                      "no_visible_exit": 1})
                self.assertEqual(report["decisions"]["linked_lots"], 2)
                self.assertEqual(report["economic"]["without_result"], 3)
                self.assertTrue(report["synthetic"])
                self.assertEqual(Path(info["paper_sales"]).read_bytes(), original)
