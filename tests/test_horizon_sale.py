"""Independent synthetic opening, sale and settlement paths for the two long horizons."""

import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from stock_pick_lab.economics import _size, _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_sale import replay_sale
from tests.test_evidence import fixture

LEVELS = Fraction(96), Fraction(108)


def history(n=15, **profile):
    data = fixture(count=200 + n)
    data.update(cost_bps=20)
    data.update(profile)
    for i, bar in enumerate(data["bars"][::2]):
        close = min(100, 80 + i / 9)
        bar.update(open=close, high=close + 1, low=close - 1, close=close, volume=100000)
    return data


def bar(data, day, **changes):
    data["bars"][2 * (199 + day)].update(changes)


def action(data, day, **terms):
    listing = data["listings"][0]
    data["actions"].append({
        "ticker": listing["ticker"], "issuer": listing["issuer"],
        "ex_date": data["sessions"][199 + day]["date"],
        "known_at": data["sessions"][198 + day]["decision"], **terms,
    })


def inputs(data, multiple=1, capital=10000, levels=LEVELS):
    view = Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()
    row, = view.candidates(199)
    assert row["status"] == "WATCH"
    row.update(stop=float(levels[0]), target=float(levels[1]))
    return [view, row, view.sessions[199], view.sessions[200:], _terms(view, None, capital, multiple), capital, levels]


def run_sale(data, **kwargs):
    result = replay_sale(*inputs(data, **kwargs))
    json.dumps(result, allow_nan=False)
    return result


class HorizonSaleTests(unittest.TestCase):
    def test_full_budget_time_exit_and_both_slipped_cost_cases(self):
        for n in (15, 90):
            data = history(n, buy_tax_bps=12, sell_tax_bps=5)
            bar(data, n, close=101)
            for multiple in (1, 2):
                result = run_sale(data, multiple=multiple)
                self.assertEqual((result["status"], result["reason"]), ("completed", "time"))
                self.assertEqual(result["day"], data["sessions"][-1]["date"])
                self.assertEqual(result["quantity"], 99)
                entry, sale = 100 * (1 + .0005 * multiple), 101 * (1 - .0005 * multiple)
                debit = entry * 99 * (1 + .0022 * multiple)
                proceeds = sale * 99 * (1 - .0015 * multiple)
                self.assertAlmostEqual(result["gross_return"], sale / entry - 1)
                self.assertAlmostEqual(result["net_pnl"], proceeds - debit)
                self.assertAlmostEqual(result["net_return"], proceeds / debit - 1)
                self.assertTrue(result["sale_rise"] and result["win"])

    def test_ambiguous_day_exact_stop_and_target_and_opening_priority(self):
        for opening, low, high, reason, raw in (
            (100, 96, 108, "stop", 96), (100, 99, 108, "target", 108),
            (94, 93, 110, "stop", 94), (109, 95, 110, "target", 108),
            (108, 95, 110, "target", 108),
        ):
            data = history()
            bar(data, 7, open=opening, low=low, high=high)
            result = run_sale(data)
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["day"], data["sessions"][206]["date"])
            self.assertAlmostEqual(result["exit"], raw * .9995)
            attempt, = result["attempts"]
            self.assertEqual(attempt["opening"], opening)
            self.assertEqual(attempt["stop_gap_per_share"], max(96 - opening, 0))
            self.assertEqual(attempt["target_capped"], opening > 108)
            self.assertEqual(attempt["target_cap_per_share"], max(opening - 108, 0))
            self.assertEqual(attempt["raw"], raw)
            self.assertEqual(datetime.fromisoformat(result["label_available_at"]),
                             datetime.fromisoformat(data["sessions"][-1]["decision"]))

    def test_initial_target_block_retains_trigger_and_retries_at_capped_or_lower_open(self):
        for opening in (94, 103, 112):
            data = history()
            bar(data, 1, high=108, volume=15000)  # entry of 99 leaves capacity of 51
            bar(data, 2, volume=0)
            bar(data, 3, open=opening, low=min(93, opening), high=max(101, opening + 1))
            result = run_sale(data)
            self.assertEqual(result["reason"], "target_retry")
            self.assertEqual(result["target_trigger_day"], data["sessions"][200]["date"])
            self.assertEqual(result["retry_days"], [r["date"] for r in data["sessions"][201:203]])
            self.assertAlmostEqual(result["exit"], min(opening, 108) * .9995)
            self.assertEqual(result["attempts"][-1]["target_cap_per_share"], max(opening - 108, 0))
            self.assertEqual(result["attempts"][-1]["stop_gap_per_share"], max(96 - opening, 0))
            self.assertEqual(result["day"], data["sessions"][202]["date"])

    def test_open_at_upper_limit_blocks_a_lower_capped_sale_and_retries_after_split(self):
        data = history()
        bar(data, 2, open=110, high=110, limit_down=90, limit_up=110)
        action(data, 3, kind="split", numerator=2, denominator=1)
        bar(data, 3, open=51, low=50, high=56, close=55)
        result = run_sale(data)
        self.assertEqual(result["reason"], "target_retry")
        self.assertEqual(result["attempts"][0]["blocked_by"], "price_limit")
        self.assertEqual(result["exit_quantity"], 198)
        self.assertEqual(result["exit"], 50.9745)
        self.assertEqual(result["target_trigger_day"], data["sessions"][201]["date"])

    def test_recurring_levels_are_compared_before_rounding_to_display_precision(self):
        data = history()
        bar(data, 1, low=96, high=108)
        delta = Fraction(1, 7 * 10**17)
        result = run_sale(data, levels=(Fraction(96) - delta, Fraction(108) + 2 * delta))
        self.assertEqual(result["reason"], "time")
        self.assertEqual(run_sale(data)["reason"], "stop")

    def test_exact_zero_gross_and_net_are_not_wins(self):
        data = history(cost_bps=0)
        bar(data, 1, open=99.95)
        bar(data, 15, close=100.05)
        result = run_sale(data)
        self.assertEqual((result["net_pnl"], result["gross_return"], result["net_return"]), (0, 0, 0))
        self.assertFalse(result["sale_rise"] or result["win"])
        self.assertEqual(result["sale_labels"]["price"]["result"], "breakeven")
        self.assertEqual(result["sale_labels"]["economic"]["result"], "breakeven")

    def test_equal_display_prices_do_not_hide_tiny_realized_signs(self):
        data = history(cost_bps=0)
        bar(data, 1, low=100)
        for sign, outcome in ((-1, "loss"), (0, "breakeven"), (1, "win")):
            with self.subTest(sign=sign):
                target = (Fraction("100.05") + Fraction(sign, 10**24)) / Fraction(".9995")
                result = run_sale(data, levels=((300 - target) / 2, target))
                self.assertEqual(result["entry"], result["exit"])
                self.assertEqual(result["win"], sign > 0)
                self.assertEqual(result["sale_rise"], sign > 0)
                labels = result["sale_labels"]
                self.assertEqual(labels["price_rise"], sign > 0)
                self.assertEqual(labels["price"], labels["economic"])
                self.assertEqual(labels["price"]["result"], outcome)
                self.assertEqual(Decimal(labels["price"]["net_pnl"]), sign * Decimal("99e-24"))

    def test_local_turnover_after_split_and_settled_income_reconcile_once_for_both_paths(self):
        ticket = {"name": "ticket", "increment": .01, "fixed": .15}
        charges = {"version": 2, "buy": [ticket], "sell": [ticket],
                   "session": [dict(ticket, name="daily", fixed=.1)]}
        data = history(cost_bps=0, charges=charges, unit_scale=.01, lot_size=10)
        bar(data, 0, volume=10500)
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=50, high=51, low=49, close=50)
        paid = data["sessions"][202]
        action(data, 3, kind="dividend", amount=5, pay_date=paid["date"], settled_at=paid["close"])
        bar(data, 3, open=45, low=44, high=49, close=47)
        view, row, signal, period, terms, capital, levels = inputs(data)
        sale = replay_sale(view, row, signal, period, terms, capital, levels)
        self.assertEqual((sale["quantity"], sale["exit_quantity"]), (100, 200))
        self.assertFalse(sale["sale_rise"])
        self.assertTrue(sale["win"])
        labels = sale["sale_labels"]
        self.assertEqual(labels["version"], 1)
        self.assertFalse(labels["price_rise"])
        # Purchase value 100.05, sale value 97.951, two invoices of 0.25.
        self.assertEqual(Decimal(labels["gross_price_pnl"]), Decimal("-2.099"))
        self.assertEqual(Decimal(labels["charges"]), Decimal(".5"))
        self.assertEqual(Decimal(labels["settled_income"]), 10)
        self.assertEqual(labels["price"]["result"], "loss")
        self.assertEqual(Decimal(labels["price"]["net_pnl"]), Decimal("-2.599"))
        self.assertEqual(labels["economic"]["result"], "win")
        self.assertEqual(Decimal(labels["economic"]["net_pnl"]), Decimal("7.401"))
        self.assertAlmostEqual(labels["economic"]["net_return_pct"], 100 * sale["net_return"])
        self.assertAlmostEqual(labels["price"]["net_return_pct"], -259.9 / 100.3)
        plan = _size(view, row, signal, terms, Decimal(1000), Decimal(50))
        position = HorizonPosition(row, signal, period, terms, plan, levels)
        for i in (200, 201):
            self.assertNotIn("sale_labels", position.advance(view.at(i).market()))
        funded = position.advance(view.at(202).market())
        self.assertEqual(funded["sale_labels"], labels)
        self.assertEqual(position.proceeds - position.cost, Decimal(labels["economic"]["net_pnl"]))

    def test_blocked_stop_or_last_sale_never_becomes_a_fill(self):
        for day, fields in ((1, {"low": 96, "volume": 15000}), (15, {"volume": 100}),
                            (15, {"high": 108, "limit_up": 108, "limit_down": 90}),
                            (7, {"low": 96, "limit_up": 110, "limit_down": 96})):
            data = history()
            bar(data, day, **fields)
            result = run_sale(data)
            self.assertEqual(result["status"], "unresolved")
            self.assertNotIn("sale_labels", result)
            self.assertEqual(result["day"], data["sessions"][199 + day]["date"])
            self.assertIsNone(result["exit"])
            for key in ("net_pnl", "gross_return", "net_return", "sale_rise", "win"):
                self.assertIsNone(result[key])

    def test_entry_uses_raw_and_slipped_prices_and_prior_volume_caps(self):
        for opening, levels in ((100.5, LEVELS), (99.49, LEVELS),
                                (100.2, (Fraction("99.9"), Fraction("100.2"))),
                                (100.15, (Fraction("99.9"), Fraction("100.2")))):
            data = history()
            bar(data, 1, open=opening)
            result = run_sale(data, levels=levels)
            self.assertEqual(result["status"], "unfilled")
            self.assertNotIn("sale_labels", result)
            self.assertIsNone(result["entry"])
        data = history(lot_size=10, unit_scale=.01)
        bar(data, 0, volume=3199)
        bar(data, 1, open=99.5)
        result = run_sale(data)
        self.assertEqual(result["quantity"], 30)
        self.assertEqual(result["prior_volume_cap"], 30)
        self.assertAlmostEqual(result["outlay"], 30 * 99.5 * .01 * 1.0005 * 1.001)
        bar(data, 1, volume=2999)
        self.assertEqual(run_sale(data)["reason"], "entry_capacity")
        bar(data, 0, volume=999)
        self.assertEqual(run_sale(data)["reason"], "size_below_lot")

    def test_shared_session_fee_and_separate_exit_invoice(self):
        line = {"name": "ticket", "increment": .01, "fixed": 1}
        schedule = {"version": 2, "buy": [line], "sell": [line],
                    "session": [dict(line, name="daily", fixed=2)]}
        data = history(cost_bps=0, charges=schedule)
        for multiple in (1, 2):
            self.assertEqual(run_sale(data, multiple=multiple)["costs"], 6 * multiple)
            same = deepcopy(data)
            bar(same, 1, high=108)
            result = run_sale(same, multiple=multiple)
            self.assertEqual(result["costs"], 4 * multiple)
            self.assertEqual(Decimal(result["sale_labels"]["charges"]), 4 * multiple)
            self.assertEqual(result["charge_timing"], "same_session")

    def test_split_translates_targets_and_price_return_uses_the_actual_share_count(self):
        data = history()
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=50, high=54, low=49, close=53)
        result = run_sale(data)
        self.assertEqual(result["reason"], "target")
        self.assertEqual((result["quantity"], result["exit_quantity"]), (99, 198))
        self.assertAlmostEqual(result["gross_return"], 54 * 2 * .9995 / 100.05 - 1)
        self.assertTrue(result["sale_rise"])
        self.assertEqual(result["adjustments"][0]["target"], 54)
        data["actions"][0].update(numerator=1, denominator=2)
        self.assertEqual(run_sale(data)["reason"], "unsupported_split")

    def test_entry_day_split_and_dividend_do_not_credit_a_new_owner(self):
        data = history()
        action(data, 1, kind="split", numerator=2, denominator=1)
        bar(data, 0, volume=1000)
        bar(data, 1, open=50, low=49, high=54, close=51)
        self.assertEqual(run_sale(data)["quantity"], 20)
        data = history()
        action(data, 1, kind="dividend", amount=10)
        bar(data, 1, open=90, low=89, high=98, close=97)
        result = run_sale(data)
        self.assertEqual(result["reason"], "target")
        self.assertEqual(result["distributions"], 0)
        self.assertAlmostEqual(result["entry"], 90 * 1.0005)

    def test_dividend_after_entry_can_fund_a_win_without_sale_price_rise(self):
        data = history()
        action(data, 2, kind="dividend", amount=10)
        bar(data, 2, open=90, low=89, high=98, close=97)
        pending = run_sale(data)
        self.assertEqual(pending["reason"], "dividend_unresolved")
        self.assertNotIn("sale_labels", pending)
        payment = data["sessions"][206]
        data["actions"][0].update(pay_date=payment["date"], settled_at=payment["close"])
        result = run_sale(data)
        self.assertEqual(result["reason"], "target")
        self.assertEqual(result["distributions"], 990)
        self.assertAlmostEqual(result["gross_return"], 98 * .9995 / 100.05 - 1)
        self.assertFalse(result["sale_rise"])
        self.assertTrue(result["win"])
        self.assertAlmostEqual(result["net_pnl"], 99 * (98 * .9995 * .999 + 10 - 100.05 * 1.001))

    def test_missing_price_and_unconfirmed_inventory_in_exposure_are_unknown(self):
        for bad in ("receipt", "review", "action", "locked", "limit"):
            data = history()
            if bad == "receipt":
                bar(data, 4, received_at=(datetime.fromisoformat(data["sessions"][-1]["decision"])
                                          + timedelta(microseconds=1)).isoformat())
            if bad == "review":
                del data["sessions"][203]["actions_reviewed_at"]
            if bad == "action":
                action(data, 2, kind="split", numerator=2, denominator=1)
                data["actions"][0]["known_at"] = data["sessions"][201]["open"]
            if bad == "locked":
                bar(data, 1, low=100, high=100)
            if bad == "limit":
                bar(data, 1, high=100.05, limit_down=90, limit_up=100.05)
            result = run_sale(data)
            self.assertEqual(result["status"], "unresolved", bad)
            self.assertIsNone(result["net_return"])
        data = history()
        del data["sessions"][203]["actions_reviewed_at"]
        bar(data, 1, low=96)
        self.assertEqual(run_sale(data)["reason"], "stop")

    def test_wrong_session_lengths_clocks_terms_and_inputs_fail(self):
        data = history()
        args = inputs(data)
        view, row, signal, period, _, _, levels = args
        for i, invalid in ((1, dict(row, status="NO_TRADE")), (1, dict(row, volume=True)),
                           (2, datetime.fromisoformat(signal.isoformat())), (3, period[:5]), (3, period[::-1]),
                           (3, period[1:] + period[-1:]), (5, False), (6, levels[::-1])):
            supplied = args.copy()
            supplied[i] = invalid
            with self.subTest(i=i), self.assertRaises(ValueError):
                replay_sale(*supplied)
        early = Evidence(_Manifest(data), view.as_of, view.evidence.cutoff - timedelta(microseconds=1)).market()
        with self.assertRaises(ValueError):
            replay_sale(early, *args[1:])
        del data["cost_bps"]
        self.assertEqual(run_sale(data)["reason"], "costs_unknown")
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            self.assertEqual(replay_sale(*args)["reason"], "time")
