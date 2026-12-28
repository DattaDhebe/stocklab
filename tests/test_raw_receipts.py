"""A damaged projected quote cannot settle a sale or supply a response."""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence
from stock_pick_lab.paper_sales import review_sales
from stock_pick_lab.reaction_prices import reaction_prices
from tests.test_purchase_checks import automatic, purchase
from tests.test_reaction_prices import market, prices
from tests.test_sale_chain import records, stamp

_STOCK = "XNAS:007.A"
_DAMAGES = ({"volume": 300.5}, {"volume": True}, {"volume": 10**18}, {"high": float("inf")},
            {"low": -1}, {"symbol": "OTHER"}, "missing", "late")


def _damage(view, ticker, index, changes):
    day = view.sessions[index]
    if changes == "missing":
        del view.evidence.received[ticker][day]
    elif changes == "absent":
        del view.series[ticker][day]
    elif changes == "late":
        view.evidence.received[ticker][day] = view.evidence.cutoff + timedelta(seconds=1)
    else:
        view.series[ticker][day] = replace(view.series[ticker][day], **changes)


def _sale(data, chain):
    sessions = data["sessions"]
    book = {k: data[k] for k in ("source_id", "calendar_id", "exchange", "currency", "unit_scale")}
    entry = {"id": "buy", "filled_at": sessions[24]["open"], "received_at": sessions[24]["close"],
             "price": "100", "quantity": 1, "fee": "0"}
    sale = {"id": "sell", "filled_at": sessions[27]["open"], "received_at": sessions[27]["close"],
            "price": "103", "quantity": 1, "fee": "0"}
    lot = {"id": "one", "ticker": _STOCK, "issuer": "CITY", "entry": entry, "exit": sale}
    book.update(format=1, kind="paper_sales", synthetic=True, lots=[lot])
    if chain:
        position, execution = records(lot, sessions[25]["close"], "105", "3", "3")
        book.update(format=3, positions=[position], executions=[execution])
    return book


def _audit_damaged(view, path, index, changes):
    project = Evidence.market

    def damaged(evidence, *args, **kwargs):
        result = project(evidence, *args, **kwargs)
        _damage(result, _STOCK, index, changes)
        return result

    with patch.object(Evidence, "market", damaged):
        return review_sales(view, path)


class RawReceiptTests(unittest.TestCase):
    def test_previous_session_approval_cannot_rely_on_damaged_volume(self):
        data = prices()
        view = market(data)
        book = _sale(data, chain=True)
        check = purchase(book["lots"][0])
        book["purchase_checks"] = [check]
        for side in ("steps", "decisions"):
            check["entry_history"][side][0]["observed_at"] = stamp(data["sessions"][23]["close"], seconds=-1)
        automatic(check)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "sales.json"
            path.write_text(json.dumps(book), encoding="utf-8")
            self.assertEqual(review_sales(view, path)["economic"]["wins"], 1)
            # A completed session bar is optional for this earlier approval.
            self.assertEqual(_audit_damaged(view, path, 23, "absent")["economic"]["wins"], 1)
            for changes in _DAMAGES:
                with self.subTest(changes=changes):
                    report = _audit_damaged(view, path, 23, changes)
                    self.assertEqual(report["states"], {"unavailable": 1})
                    self.assertIsNone(report["details"][0]["sale_labels"])
                    self.assertEqual(report["details"][0]["purchase_volume"]["stage"], "approval")
                    self.assertEqual(report["chain"]["matched_sales"], 0)

    def test_unusable_entry_exit_or_intervening_mark_cannot_confirm_a_win(self):
        data = prices()
        view = market(data)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "sales.json"
            for index in (24, 25, 27):
                path.write_text(json.dumps(_sale(data, chain=index == 25)), encoding="utf-8")
                self.assertEqual(review_sales(view, path)["economic"]["wins"], 1)
                for changes in _DAMAGES:
                    with self.subTest(index=index, changes=changes):
                        report = _audit_damaged(view, path, index, changes)
                        self.assertEqual(report["states"], {"unavailable": 1})
                        self.assertIsNone(report["details"][0]["sale_labels"])
                        for key in ("economic", "price"):
                            self.assertEqual(report[key]["completed"], 0)
                        if index == 25:
                            self.assertEqual(report["chain"]["reasons"], {"chain_bar": 1})

    def test_damaged_event_response_is_local_to_its_historical_view(self):
        view = market(prices())
        for ticker in (_STOCK, view.benchmark):
            for changes in (*_DAMAGES, {"close": 1000}, {"open": True}):
                with self.subTest(ticker=ticker, changes=changes):
                    prefix = view.at(25).market()
                    _damage(prefix, ticker, 25, changes)
                    report = reaction_prices(view, _STOCK, "CITY", 25, view.sessions[22], cache={(view, 25): prefix})
                    first = report["horizons"]["1"]
                    self.assertIsNone(first["excess_pp"])
                    self.assertIsNone(first["benchmark_return_pct"])
                    if ticker == _STOCK:
                        self.assertEqual(first["status"], "unavailable")
                        self.assertIsNone(first["stock_return_pct"])
                        for key in ("opening_gap_pct", "open_to_close_pct", "relative_volume"):
                            self.assertIsNone(report[key])
                    else:
                        self.assertEqual(first["stock_return_pct"], 5.)
                        self.assertEqual(first["reason"], "benchmark_unavailable")
                    self.assertEqual(report["horizons"]["3"]["excess_pp"], 1.)

    def test_bad_baseline_quote_removes_both_neighboring_pairs_only(self):
        view = market(prices())
        for ticker in (_STOCK, view.benchmark):
            with self.subTest(ticker=ticker):
                prior = view.at(21).market()
                _damage(prior, ticker, 6, {"volume": 7.5})
                report = reaction_prices(view, _STOCK, "CITY", 25, view.sessions[22], cache={(view, 21): prior})
                self.assertEqual(report["baseline_pairs"], 18)
                self.assertEqual(report["horizons"]["1"]["excess_pp"], 4.)
