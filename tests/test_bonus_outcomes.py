"""A bonus announcement says nothing about when additional units can be sold."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from stock_pick_lab.economics import _terms, compare_strategies
from stock_pick_lab.horizon_coverage import coverage, window_views
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.opening_audit import OpeningLedger
from stock_pick_lab.paper_sales import review_sales
from stock_pick_lab.portfolio_risk import review_risk
from stock_pick_lab.quotes import review_quotes
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer
from tests.test_portfolio_risk import account, snapshot
from tests.test_quote_disputes import at, case
from tests.test_sale_chain import records
from tests.test_stop_budget import _OTHER, _book

_LISTING = {"ticker": "XNAS:007.A", "issuer": "CITY"}


def _bonus(data, index):
    sessions = data["sessions"]
    data["actions"] = [{**_LISTING, "kind": "bonus", "numerator": 1, "denominator": 1,
                        "known_at": sessions[index - 1]["decision"] if index else "2025-01-05T13:00:00Z",
                        "ex_date": sessions[index]["date"]}]


class BonusOutcomes(unittest.TestCase):
    def _file(self, book):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "paper.json"
        path.write_text(json.dumps(book), encoding="utf-8")
        return path

    def test_five_session_independent_and_reserved_outcomes_agree(self):
        tape = Tape()
        for day in tape.sessions[-5:-3]:
            with self.subTest(day=day):
                tape.actions = [{"kind": "bonus", "ex_date": day, "known_before_open": True,
                                 "numerator": 1, "denominator": 1}]
                sale = tape.outcome()
                self.assertEqual((sale["status"], sale["reason"]), ("unresolved", "unsupported_action"))
                self.assertIsNone(sale["net_pct"])
                shared = compare_strategies(tape)["normal"]["shared_cash"]
                self.assertEqual(shared["outcomes"], {"unsupported_action": 1})
                self.assertIsNone(shared["ending_cash"])

    def test_coverage_and_execution_stop_on_the_ex_date_including_entry(self):
        data = fixture(count=345)
        row = offer(market(data), 252)
        for index, horizon in ((253, 15), (254, 90)):
            with self.subTest(index=index):
                _bonus(data, index)
                view = market(data)
                signal, day = view.sessions[252], str(view.sessions[index])
                period, original, _ = window_views(view, 252, horizon)
                terms = _terms(view, None, 100000)
                result = replay_sale(original, row, signal, period, terms, 100000, row["levels"])
                self.assertEqual((result["status"], result["reason"], result["day"]),
                                 ("unresolved", "unsupported_action", day))
                self.assertEqual(result["entry"] is None, index == 253)
                self.assertEqual(result["adjustments"], [])
                self.assertIsNone(result["net_pnl"])
                self.assertEqual(coverage(original, row, signal, period),
                                 {"complete": False, "first_gap": day, "reason": "unsupported_action"})

    def test_funded_books_retain_last_pre_event_valuation_without_a_sale(self):
        data = fixture(count=270)
        row = offer(market(data), 252)
        for index in (253, 254):
            _bonus(data, index)
            view = market(data)
            for scenario in compare(view, {252: [row]})["scenarios"]:
                for arm in ("original", "confirmed"):
                    book = scenario[arm]
                    self.assertEqual(book["halt"]["reason"], "unsupported_action")
                    self.assertEqual(book["halt"]["date"], str(view.sessions[index]))
                    self.assertEqual(book["last_valued"], str(view.sessions[index - 1]))
                    self.assertEqual((book["sales"]["completed"], book["unfilled"]), (0, 0))
                    self.assertIsNone(book["ending_cash"])

    def test_early_sale_stands_but_the_full_window_is_incomplete(self):
        data = fixture(count=270)
        row = offer(market(data), 252)
        data["bars"][2 * 253]["low"] = 100
        _bonus(data, 254)
        view = market(data)
        signal = view.sessions[252]
        period, original, _ = window_views(view, 252, 15)
        sale = replay_sale(original, row, signal, period, _terms(view, None, 100000), 100000, row["levels"])
        self.assertEqual((sale["reason"], sale["day"]), ("stop", str(period[0])))
        self.assertEqual(coverage(original, row, signal, period)["reason"], "unsupported_action")

    def test_opening_reconciliation_cannot_assume_delivery_or_cash(self):
        data = fixture(count=255)
        _bonus(data, 254)
        view = market(data)
        row = dict(_LISTING, close=125)
        ledger = OpeningLedger(capped=False)
        lot = SimpleNamespace(signal=view.sessions[-2], row=row, position=SimpleNamespace(_lot=None))
        ledger.reserve(lot.signal, row, {"quantity": 4, "reserved": 510, "planned_stop_loss": 20})
        with self.assertRaisesRegex(ValueError, "Unsupported opening action"):
            ledger.observe(view, lot, {})

    def test_paper_sale_withholds_both_labels_only_for_affected_dates(self):
        data = fixture(count=6)
        book = {k: data[k] for k in ("source_id", "calendar_id", "exchange", "currency", "unit_scale")}
        for index in (1, 2, 3):
            data["bars"][index * 2].update(low=99, high=105, open=99 + index, close=99 + index)

        def fill(index):
            session = data["sessions"][index]
            return {"id": f"fill-{index}", "filled_at": session["open"], "received_at": session["close"],
                    "price": str(data["bars"][index * 2]["open"]), "fee": "0", "quantity": 10}

        lot = dict(_LISTING, id="example", entry=fill(1), exit=fill(3))
        book.update(format=1, kind="paper_sales", synthetic=True, lots=[lot])
        plain = self._file(book)
        holding, execution = records(lot, data["sessions"][2]["close"], "101", "20", "2")
        linked = self._file(dict(book, format=3, positions=[holding], executions=[execution]))
        for path in (plain, linked):
            for index in (0, 1, 2, 3, 4):
                with self.subTest(index=index, linked=path == linked):
                    _bonus(data, index)
                    report = review_sales(market(data), path)
                    affected = 1 <= index <= 3
                    self.assertEqual(report["details"][0]["reason"], "unsupported_action" if affected else None)
                    for label in ("price", "economic"):
                        self.assertEqual(report[label]["completed"], int(not affected))

    def test_raw_quotes_stand_but_no_new_protection_or_trend_is_inferred(self):
        data, pair = case()
        previous, today = data["sessions"][-2:]
        today["actions_reviewed_at"] = at(data, 3)
        listing = pair["listings"][0]
        reference = listing.pop("selection")["input_id"]
        _bonus(data, -1)
        for pending in (None, "stop"):
            listing["protection"] = {"input_id": reference, "observed_at": previous["decision"],
                                     "signal_date": previous["date"], "stop": 110, "target": 140, "pending": pending}
            row = review_quotes(market(data), self._file(pair))["rows"][0]
            self.assertEqual(row["status"], "within_tolerance")
            audit = row["protection"]
            self.assertEqual(audit["level_reason"], "action_unavailable")
            self.assertEqual(audit["status"], "pending" if pending else "withheld")
            self.assertEqual(audit["trigger"], pending)
            for field in ("effective_stop", "effective_target", "trend_exit"):
                self.assertIsNone(audit[field])

    def test_portfolio_valuation_cannot_infer_opening_units_from_bonus_notice(self):
        data = fixture(count=1)
        _bonus(data, 0)
        report = review_risk(market(data), self._file(account(snapshot(0, 100))))
        row = report["reviews"][0]
        self.assertEqual(row["status"], "withheld")
        self.assertIn("unresolved_opening_units", row["reasons"])
        self.assertIsNone(row["primary"])
        self.assertIsNone(row["secondary"])

    def test_proposal_only_bonus_prevents_sizing_and_preserves_unrelated_marks(self):
        data = fixture(count=1)
        data["listings"].append({**data["listings"][0], **_OTHER})
        _bonus(data, 0)
        data["actions"][0].update(_OTHER)
        row = review_risk(market(data), self._file(_book()))["reviews"][0]
        self.assertEqual(row["proposal_reasons"], ["unresolved_opening_units"])
        self.assertEqual(row["entry_check"], "proposal_unavailable")
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["primary"]["equity"], "2000")
