"""Synthetic fifth-close panels with overlapping lists and separate execution clocks."""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab.economics import _fill
from stock_pick_lab.forecasts import reserve_forecast
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.validation import _digest
from tests import test_forecasts
from tests.test_evidence import fixture


def _population(*args, **kwargs):
    data = fixture(*args, **kwargs)
    first = data["listings"][0]
    bars = [bar for bar in data["bars"] if bar["ticker"] == first["ticker"]]
    for symbol in "ABCD":
        identity = {"issuer": symbol, "ticker": data["exchange"] + ":" + symbol}
        data["listings"].append(dict(first, **identity))
        prices = [dict(bar, **identity) for bar in bars]
        if symbol == "A":
            prices[254]["low"] = 115  # Stopped before the fifth close rose.
        elif symbol == "B":
            prices[254].update(open=130, high=131)
        elif symbol == "C":
            prices[258]["received_at"] = data["sessions"][259]["open"]
        data["bars"].extend(prices)
    return data


class WindowOutcomes(unittest.TestCase):
    def setUp(self):
        case = self.case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        with patch.object(test_forecasts, "fixture", side_effect=_population):
            case.setUp()
        snapshot, request = case.inputs(253)
        data = json.loads(request.read_text())
        for row in data["forecasts"]:
            row["probability"] = {"A": .96, "B": .8, "C": .72, "D": .6, "CITY": .3}[row["issuer"]]
        request.write_text(json.dumps(data))
        with patch("stock_pick_lab.forecasts._now", return_value=case.market.at(253).cutoff + timedelta(seconds=2)):
            self.receipt = reserve_forecast(case.view(253), case.book, case.study_id, snapshot, request)

    def test_all_rankings_share_one_simulation_per_name_and_cost(self):
        with patch("stock_pick_lab.shortlist._fill", wraps=_fill) as simulate:
            report = self.case.review(258)
        audit = report["window_audit"]
        self.assertEqual(audit["sha256"], _digest(audit["windows"]))
        first, second = audit["windows"]
        self.assertEqual(first["recorded_utc"], self.receipt["recorded_utc"])
        self.assertEqual((first["watch"], first["scored"], first["abstentions"]), (5, 5, 0))
        self.assertEqual(second["registration"], "missed")
        self.assertEqual(simulate.call_count, 2 * len(first["selections"]))
        choices = {s["ticker"]: s for s in first["selections"]}
        self.assertEqual(len(choices), len(first["selections"]))
        self.assertEqual(set(choices), set().union(*first["shortlists"].values()))
        self.assertNotIn("XNAS:D", choices)
        for arm, tickers in first["shortlists"].items():
            for rank, key in enumerate(tickers, 1):
                self.assertEqual(choices[key]["ranks"][arm], rank)
        for costs in ("normal", "doubled"):
            graded = report["all"]["direction"][costs]
            self.assertEqual(graded["scored"]["scored"], 5)
            sale = choices["XNAS:A"]["outcomes"][costs]
            self.assertEqual((sale["reason"], sale["date"], sale["correct"], sale["net_win"]),
                             ("stop", first["entry_date"], True, False))
            self.assertEqual(sale["label_available_at"], first["matures_at_utc"])
            refused = choices["XNAS:B"]["outcomes"][costs]
            self.assertEqual((refused["status"], refused["reason"], refused["quantity"]), ("unfilled", "open_gap", 0))
            unknown = choices["XNAS:C"]["outcomes"][costs]
            self.assertEqual((unknown["direction"], unknown["status"]), ("unknown", "unresolved"))
            self.assertGreater(unknown["quantity"], 0)
            for grade in (refused, unknown):
                self.assertTrue(all(grade[k] is None for k in ("correct", "exit", "net_pnl", "net_win")))

    def test_late_receipt_is_not_an_early_grade(self):
        at_close, after = self.case.review(258), self.case.review(259)
        first = at_close["window_audit"]
        latest = after["window_audit"]
        self.assertNotEqual(first["sha256"], latest["sha256"])
        self.assertEqual(first["windows"][0]["shortlists"], latest["windows"][0]["shortlists"])
        late = next(s for s in latest["windows"][0]["selections"] if s["issuer"] == "C")
        sale = late["outcomes"]["normal"]
        self.assertEqual(sale["status"], "completed")
        self.assertEqual(late["due_date_outcomes"]["normal"]["status"], "unresolved")
        self.assertEqual(after["due_date_comparison"]["all"], at_close["all"])
        for cost in ("normal", "doubled"):
            changes = after["outcome_revisions"]["all"][cost]
            self.assertEqual(changes["compared"], len(latest["windows"][0]["selections"]))
            self.assertEqual(changes["newly_completed"], 1)
            self.assertEqual(changes["net_win_flipped"], 0)
        self.assertIsNone(after["due_date_comparison"]["disjoint"]["economics"])
        self.assertIsNotNone(after["disjoint"]["economics"])
        self.assertGreater(sale["label_available_at"], latest["windows"][0]["matures_at_utc"])
        self.assertEqual(latest["sha256"], self.case.review(259, window_limit=0)["window_audit"]["sha256"])

    def test_wrong_cost_receipt_cannot_change_the_audit_or_an_individual_history(self):
        def other_case(market, plan, day, period, terms):
            return _fill(market, plan, day, period, replace(terms, multiple=3 - terms.multiple))

        with patch("stock_pick_lab.shortlist._fill", other_case), self.assertRaises(ValueError):
            self.case.review(258, window_limit=0)
        market = self.case.view(258)
        history = load_forecast_history(market, self.case.book, self.case.study_id)
        with patch("stock_pick_lab.history._fill", other_case), self.assertRaises(ValueError):
            history.last_mature(market, "XNAS:A")

    def test_base_session_has_no_elapsed_signal_and_an_empty_digest(self):
        audit = self.case.review(252)["window_audit"]
        self.assertEqual(audit, {"windows": [], "total": 0, "omitted": 0, "sha256": _digest([]),
                                 "coverage": {"selection_sessions": 0, "gap_sessions": 0,
                                              "due_date_gap_sessions": 0}})
