"""Frozen sale estimates remain independent of the direction decision."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.economics import _fill, _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.history import load_forecast_history
from tests import test_profit_book
from tests.test_economics import Tape


class FixedSaleLabelsTest(unittest.TestCase):
    def test_flat_execution_and_tiny_losses_are_not_rounded_into_wins_or_breakevens(self):
        tape = Tape()
        # Opposite slippage on these opening and closing prices exactly cancels.
        tape.edit(1, open=99.95)
        for fee, close, result in ((0, 100.05, "breakeven"), (10, 100.05, "loss"),
                                   (1e-120, 100.05, "loss"), (0, 100.05000000001, "win"),
                                   (0, 100.04999999999, "loss")):
            with self.subTest(fee=fee, close=close):
                tape.edit(5, close=close)
                fill = tape.outcome(cost_bps=fee)
                labels = fill["sale_labels"]
                qty = fill["quantity"]
                buy = Decimal("99.95") * Decimal("1.0005") * qty
                sell = Decimal(str(close)) * Decimal(".9995") * qty
                charges = (sell + buy) * Decimal(str(fee)) / 20000
                self.assertEqual(Decimal(labels["gross_price_pnl"]), sell - buy)
                self.assertEqual(Decimal(labels["charges"]), charges)
                self.assertEqual(Decimal(labels["price"]["net_pnl"]), sell - buy - charges)
                self.assertEqual(labels["price"]["result"], result)
                self.assertEqual(labels["economic"], labels["price"])
                self.assertEqual(labels["price_rise"], sell > buy)
                if fee != 10:
                    self.assertEqual(fill["net_pct"], 0)

    def test_split_then_dividend_accounts_for_sold_shares_and_itemized_charges_once(self):
        tape = Tape()
        tape.cost_bps = 0
        tape.unit_scale = .01
        tape.charges = {"version": 1, "buy": [{"name": "entry", "fixed": .1, "increment": .01}],
                        "sell": [{"name": "sale", "fixed": .2, "increment": .01}]}
        tape.actions = [
            {"kind": "split", "ex_date": tape.sessions[-4], "factor": 2, "known_before_open": True},
            {"kind": "dividend", "ex_date": tape.sessions[-3], "amount": 1, "known_before_open": True,
             "pay_date": tape.sessions[-2], "settled": True},
        ]
        for offset in range(2, 6):
            tape.edit(offset, open=50, low=49, high=51, close=49.5, volume=100000)
        fill = tape.outcome()
        labels = fill["sale_labels"]
        quantity = fill["quantity"]
        self.assertEqual(fill["exit_capacity"]["required_shares"], quantity * 2)
        gross = (Decimal("49.5") * 2 * Decimal(".9995") - Decimal("100.05")) * quantity / 100
        income = Decimal(quantity * 2) / 100
        self.assertEqual(Decimal(labels["gross_price_pnl"]), gross)
        self.assertEqual(Decimal(labels["charges"]), Decimal(".3"))
        self.assertEqual(Decimal(labels["settled_income"]), income)
        self.assertEqual(Decimal(labels["price"]["net_pnl"]), gross - Decimal(".3"))
        self.assertEqual(Decimal(labels["economic"]["net_pnl"]), gross + income - Decimal(".3"))
        self.assertEqual(fill["gross_pnl"], float(gross + income))
        self.assertEqual((labels["price"]["result"], labels["economic"]["result"]), ("loss", "win"))

    def test_completed_report_must_match_execution_sign_and_cash(self):
        tape = Tape()
        plan = tape.capture()["choices"][0]
        fill = _fill(tape, plan, tape.sessions[199], tape.sessions[200:], _terms(tape, None, 100000))
        for change in ({"profit": fill.profit - 1}, {"sale_above_entry": not fill.sale_above_entry},
                       {"outlay": fill.outlay + 1}, {"gross_pnl": fill.gross_pnl + 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(fill, **change).report()

    def test_stop_on_entry_day_uses_only_incremental_session_fees(self):
        for offset, fee in ((1, 3), (2, 6)):
            tape = Tape()
            tape.cost_bps = 0
            tape.charges = {"version": 2, "buy": [], "sell": [],
                            "session": [{"name": "service", "fixed": 3, "increment": 1}]}
            tape.edit(offset, low=95)
            sale = tape.outcome()
            labels = sale["sale_labels"]
            self.assertEqual(sale["reason"], "stop")
            self.assertEqual(Decimal(labels["charges"]), fee)
            self.assertEqual(Decimal(labels["price"]["net_pnl"]), Decimal(labels["gross_price_pnl"]) - fee)
            self.assertEqual(labels["price"], labels["economic"])


class SaleHistoryTest(unittest.TestCase):
    def setUp(self):
        book = test_profit_book.ProfitBookTests()
        self.addCleanup(book.doCleanups)
        book.setUp()
        self.book, self.case, self.ticker = book, book.case, book.symbol

    def latest(self, i=258, *, data=None, ticker=None):
        c = self.case
        market = c.view(i) if data is None else Evidence(_Manifest(data), c.days[i], None).market(selector="full")
        history = load_forecast_history(market, c.book, c.study_id)
        return history.last_mature(market, ticker or self.ticker)

    def prepare(self, data):
        c = self.case
        c.market = Evidence(_Manifest(data), c.days[-1], None).market(selector="full")
        c.book = c.root / "alternate"
        c.study_id = forecasts.prepare_forecasts(c.view(252), c.book, 2, c.model_id, c.days[249], .46,
                                                profit_reference=self.book.reference, joint=True)["study_id"]

    def test_negative_direction_preserves_a_separate_sale_simulation_at_the_original_terms(self):
        self.book.register_joint()
        self.book.reserve(253, .5, .5, .2)
        market = self.case.view(258)
        history = load_forecast_history(market, self.case.book, self.case.study_id)
        with (patch.object(Path, "open", side_effect=AssertionError("Unexpected file read")),
              patch.object(market, "candidates", side_effect=AssertionError("Screen rerun")),
              patch("stock_pick_lab.history._fill", wraps=_fill) as fill):
            last = history.last_mature(market, self.ticker)
        self.assertEqual(fill.call_count, 2)
        json.dumps(last, allow_nan=False)
        sale = last["sale_forecast"]
        self.assertEqual((sale["profit_probability"], sale["sale_rise_probability"]), (.5, .5))
        self.assertEqual((sale["original_rank"], sale["joint_reason"]), (1, "kept"))
        for scenario, won in (("normal", True), ("doubled", False)):
            self.assertEqual(last[scenario]["result"], "non_call")
            self.assertIsNone(last[scenario]["net_pnl"])
            result = sale[scenario]
            self.assertEqual(result["status"], "completed")
            self.assertIs(result["sale_above_entry"], True)
            self.assertIs(result["sale_rise_correct"], True)
            self.assertIs(result["net_win"], won)
            self.assertIs(result["profit_correct"], won)
        buy = Decimal("125.4") * Decimal("1.0005") * Decimal("1.00085")
        sell = Decimal("125.8") * Decimal(".9995") * Decimal(".99915")
        self.assertEqual(sale["normal"]["net_pnl"], float((sell - buy) * 79))
        sale["normal"].clear()
        self.assertTrue(history.last_mature(market, self.ticker)["sale_forecast"]["normal"]["net_win"])

    def test_abstained_direction_and_partial_sale_estimates_keep_separate_denominators(self):
        self.book.register_joint()
        self.book.reserve(253, .42, None, None)
        self.book.reserve(258, None, .49, None)
        first, second = self.latest(), self.latest(263)
        for item in (first, second):
            self.assertEqual(item["status"], "abstained")
            self.assertIsNone(item["normal"])
            self.assertIsNone(item["doubled"])
        sale = first["sale_forecast"]
        self.assertEqual(sale["joint_reason"], "missing_sale_rise")
        self.assertIsNone(sale["normal"]["sale_rise_correct"])
        # The net score is above the recorded .4 prior, yet below the .5 classification boundary.
        self.assertIs(sale["normal"]["profit_correct"], False)
        self.assertIs(sale["doubled"]["profit_correct"], True)
        sale = second["sale_forecast"]
        self.assertEqual(sale["joint_reason"], "missing_profit")
        self.assertIsNone(sale["normal"]["profit_correct"])
        self.assertIs(sale["normal"]["sale_rise_correct"], False)

    def test_all_abstentions_keep_the_outcome_but_grade_neither_estimate(self):
        self.book.reserve(253, None, None, None)
        sale = self.latest()["sale_forecast"]
        self.assertIsNone(sale["joint_reason"])
        for name in ("normal", "doubled"):
            self.assertEqual(sale[name]["status"], "completed")
            self.assertIsNone(sale[name]["profit_correct"])
            self.assertIsNone(sale[name]["sale_rise_correct"])

    def test_abstained_direction_has_independent_due_and_revised_sale_grades(self):
        self.book.reserve(253, .7, .8, None)
        data = deepcopy(self.case.data)
        data["bars"].append(dict(data["bars"][516], close=120, low=119, revision=1,
                                 received_at=data["sessions"][259]["open"]))
        last = self.latest(259, data=data)
        self.assertIsNone(last["due_date"]["normal"])
        late = last["sale_forecast"]["normal"]
        due = last["due_date"]["sale_forecast"]["normal"]
        self.assertIs(late["net_win"], False)
        self.assertIs(late["profit_correct"], False)
        self.assertIs(due["net_win"], True)
        self.assertIs(due["profit_correct"], True)
        self.assertIs(due["sale_rise_correct"], True)

    def test_stopped_sale_does_not_inherit_the_recovered_fifth_close(self):
        self.book.reserve(253, .2, .7, .8)
        data = deepcopy(self.case.data)
        data["bars"][2 * 254]["low"] = 110
        last = self.latest(data=data)
        self.assertEqual(last["normal"]["direction"], "rise")
        self.assertIs(last["normal"]["correct"], True)
        sale = last["sale_forecast"]["normal"]
        self.assertEqual(sale["net_pnl"], last["normal"]["net_pnl"])
        self.assertIs(sale["net_win"], False)
        self.assertIs(sale["sale_above_entry"], False)
        self.assertIs(sale["sale_rise_correct"], False)
        self.assertIs(sale["profit_correct"], True)

    def test_split_adjusted_sale_uses_proceeds_instead_of_raw_price_comparison(self):
        self.book.reserve(253, .7, .6, .8)
        data = deepcopy(self.case.data)
        data["actions"] = [{
            "ticker": self.ticker, "issuer": "CITY", "kind": "split", "numerator": 2, "denominator": 1,
            "ex_date": str(self.case.days[255]), "known_at": data["sessions"][254]["decision"],
        }]
        for i in range(255, 259):
            for field in ("open", "close", "low", "high"):
                data["bars"][2 * i][field] /= 2
        last = self.latest(data=data)
        self.assertEqual(last["normal"]["direction"], "unknown")
        fill = last["normal"]["execution"]
        self.assertLess(fill["exit"], fill["entry"])
        self.assertIs(last["sale_forecast"]["normal"]["sale_above_entry"], True)
        self.assertIs(last["sale_forecast"]["normal"]["sale_rise_correct"], True)
        self.assertIs(fill["sale_labels"]["price_rise"], True)

    def test_settlement_can_change_net_without_rewriting_price_or_missing_outcomes(self):
        self.book.reserve(253, .6, .2, .8)
        data = deepcopy(self.case.data)
        sessions = data["sessions"]
        data["bars"][2 * 258].update(low=124.8, close=125)
        data["actions"] = [{
            "ticker": self.ticker, "issuer": "CITY", "kind": "dividend", "amount": 2,
            "known_at": sessions[254]["decision"], "ex_date": sessions[255]["date"],
            "pay_date": sessions[257]["date"],
        }]
        pending = self.latest(data=data)
        data["actions"][0]["settled_at"] = sessions[257]["decision"]
        settled = self.latest(data=data)
        for name in ("normal", "doubled"):
            self.assertEqual(pending[name]["execution"]["reason"], "dividend_unresolved")
            self.assertNotIn("sale_labels", pending[name]["execution"])
            self.assertNotIn("sale_labels", pending["sale_forecast"][name])
            sale = settled["sale_forecast"][name]
            execution = settled[name]["execution"]
            labels = sale["sale_labels"]
            self.assertEqual(labels, execution["sale_labels"])
            self.assertIsNot(labels["price"], execution["sale_labels"]["price"])
            self.assertEqual(Decimal(labels["settled_income"]), 2 * execution["quantity"])
            self.assertEqual(labels["price"]["result"], "loss")
            self.assertEqual(labels["economic"]["result"], "win")
            self.assertEqual(float(labels["economic"]["net_pnl"]), sale["net_pnl"])
            self.assertFalse(sale["sale_above_entry"])
            self.assertTrue(sale["net_win"])
            self.assertTrue(sale["profit_correct"])
            self.assertTrue(sale["sale_rise_correct"])

    def test_unselected_watch_row_still_has_a_sale_but_an_exclusion_does_not(self):
        data = deepcopy(self.case.data)
        bars = [b for b in data["bars"] if b["ticker"] == self.ticker]
        for name in ("B", "C", "D", "E"):
            identity = {"ticker": "XNAS:" + name, "issuer": name}
            data["listings"].append({**data["listings"][0], **identity, "eligible": name != "E"})
            data["bars"].extend({**bar, **identity} for bar in bars)
        self.prepare(data)
        c = self.case
        snapshot, request = self.book.make_files(253, .6, .8, None)
        body = json.loads(request.read_bytes())
        for row in body["forecasts"]:
            if row["ticker"] == "XNAS:E":
                row.update(profit_probability=None, sale_rise_probability=None)
        request.write_text(json.dumps(body), encoding="utf8")
        with patch.object(forecasts, "_now", return_value=c.market.at(253).cutoff):
            forecasts.reserve_forecast(c.view(253), c.book, c.study_id, snapshot, request)
        excluded = self.latest(ticker="XNAS:E")
        self.assertEqual(excluded["status"], "excluded")
        self.assertNotIn("sale_forecast", excluded)
        other = self.latest(ticker="XNAS:D")["sale_forecast"]
        self.assertIsNone(other["original_rank"])
        self.assertIsNone(other["joint_reason"])
        self.assertIs(other["normal"]["net_win"], True)

    def test_exact_breakeven_counts_as_neither_a_win_nor_a_higher_sale(self):
        data = deepcopy(self.case.data)
        data["cost_bps"] = 0
        data["bars"][2 * 259].update(open=125.937, low=125.9)
        data["bars"][2 * 263].update(close=126.063, low=125.95)
        self.prepare(data)
        self.book.reserve(258, .5, .49, .8)
        last = self.latest(263)
        self.assertEqual(last["normal"]["result"], "breakeven")
        sale = last["sale_forecast"]["normal"]
        self.assertEqual(sale["net_pnl"], 0)
        self.assertIs(sale["net_win"], False)
        self.assertIs(sale["sale_above_entry"], False)
        self.assertIs(sale["profit_correct"], False)
        self.assertIs(sale["sale_rise_correct"], True)

    def test_unfilled_or_unresolved_is_never_a_negative_profit_label(self):
        self.book.reserve(253, .1, .2, None)
        for status in ("unfilled", "unresolved"):
            data = deepcopy(self.case.data)
            if status == "unfilled":
                data["bars"][2 * 254].update(open=130, high=131)
            else:
                del data["bars"][2 * 258]
            sale = self.latest(data=data)["sale_forecast"]
            for name in ("normal", "doubled"):
                self.assertEqual(sale[name], {
                    "status": status, "net_pnl": None, "sale_above_entry": None, "net_win": None,
                    "profit_correct": None, "sale_rise_correct": None,
                })

    def test_no_carry_forward_no_future_result_and_no_grading_of_a_changed_issuer(self):
        self.book.reserve(253, .8, .7)
        data = deepcopy(self.case.data)
        data["listings"].append({**data["listings"][0], "issuer": "NEW",
                                 "from": str(self.case.days[257]), "known_at": data["sessions"][257]["decision"]})
        for result, status in ((self.latest(257), "no_mature_window"), (self.latest(263), "missing"),
                               (self.latest(data=data), "identity_unknown"),
                               (self.latest(ticker="XNAS:OTHER"), "absent")):
            self.assertEqual(result["status"], status)
            self.assertNotIn("sale_forecast", result)
        self.case.book, self.case.study_id = self.book.original
        self.case.reserve(253, .7)
        self.assertNotIn("sale_forecast", self.latest())
