"""Synthetic funded replays with strictly intraday stops and opening gaps."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import _Pair
from stock_pick_lab.stop_fill_review import checked_stop_fill_review, stop_fill_review
from tests.test_horizon_funding import compare, fixture, market, offer


def observations(*venue, opening=125, low=90):
    data = fixture(*venue, count=273)
    # A constant three-unit range gives an exact stop of 116.2.
    for i in range(238, 253):
        data["bars"][2 * i].update(high=126, low=123)
    data["bars"][2 * 254].update(open=opening, low=low)
    return data


@research_arithmetic()
def replay(data, *, score="kept", signals=(252,)):
    view = market(data)
    days = tuple(view.evidence._source.calendar)
    batch = {i: [offer(view, i, score=score)] for i in signals}
    pairs = [_Pair(days, "all", signals, "swing", 15, "normal", _terms(view, None, 100000),
                   Decimal(100000), ("rank", policy, "none"), {}, 0, ("original", "confirmed"), None, 2025)
             for policy in ("standard", "intraday")]
    for i in range(252, signals[-1] + 16):
        day = view.at(i).market(view.min_turnover, selector=view.selector)
        cache = {}
        for pair in pairs:
            pair.step(i, day, batch, days[i + 1:i + 16], set(), cache)
    return *pairs, pairs[0].report()


class StopFillReviewTests(unittest.TestCase):
    def test_two_cost_levels_on_four_markets_reconcile_after_slippage_and_charges(self):
        venues = (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP", .01),
                  ("NSE", "Asia/Kolkata", "INR"), ("XTKS", "Asia/Tokyo", "JPY"))
        for venue in venues:
            with self.subTest(venue=venue):
                view = market(observations(*venue))
                cases = compare(view, {252: [offer(view, 252)]}, stop_fill_review=True)["scenarios"]
                self.assertEqual({case["costs"] for case in cases}, {"normal", "doubled"})
                for case in cases:
                    review = checked_stop_fill_review(json.loads(json.dumps(case, allow_nan=False)))
                    self.assertTrue(review["complete"])
                    self.assertFalse(review["verified_accuracy"])
                    self.assertFalse(review["trading_authority"])
                    self.assertNotIn("007.A", json.dumps(review))
                    self.assertEqual(review["benchmark_return_pct"], case["benchmark_return_pct"])
                    for method in ("original", "confirmed"):
                        change = review[method]
                        before, after = change["standard"], change["intraday"]
                        self.assertEqual(before["ledger_id"], case[method]["ledger_id"])
                        self.assertEqual(before["stop_counts"], {"gap": 0, "at_open": 0, "intraday": 1})
                        self.assertEqual((before["completed"], after["wins"]), (1, 0))
                        self.assertEqual(before["wilson_95_pct"], case[method]["sales"]["wilson_95_pct"])
                        dt = change["bridge"]
                        self.assertTrue(dt["reconciled"])
                        self.assertEqual((dt["affected"], dt["zero_spread"], dt["resized"]), (1, 0, 0))
                        gross = Decimal(dt["direct"]["gross_change"])
                        fees = Decimal(dt["direct"]["charges_change"])
                        self.assertLess(gross, 0)
                        self.assertLess(fees, 0)
                        self.assertEqual(Decimal(change["net_change"]), gross - fees)
                        self.assertEqual(dt["direct"], dt["total"])
                        self.assertEqual(dt["downstream"]["net_change"], "0")
                        self.assertLess(change["return_change_pp"], 0)
                        self.assertGreater(change["max_drawdown_change_pp"], 0)
                        self.assertAlmostEqual(after["return_pct"] - before["return_pct"], change["return_change_pp"])

    def test_gaps_at_open_and_zero_spread_are_never_repriced_to_a_worse_low(self):
        for opening, low, category in ((110, 90, "gap"), (116.2, 90, "at_open"), (125, 116.2, "intraday")):
            with self.subTest(category=category):
                report = stop_fill_review(*replay(observations(opening=opening, low=low), score="below_prior"))
                original = report["original"]
                self.assertEqual(original["standard"]["stop_counts"][category], 1)
                self.assertEqual(original["net_change"], "0")
                self.assertEqual(original["bridge"]["zero_spread"], int(category == "intraday"))
                self.assertEqual(original["bridge"]["affected"], 0)
                self.assertEqual(original["standard"]["net"], original["intraday"]["net"])
                idle = report["confirmed"]
                self.assertTrue(idle["complete"])
                self.assertEqual(idle["bridge"]["total"]["count"], 0)
                self.assertIsNone(idle["intraday"]["net_win_rate_pct"])
                self.assertIsNone(idle["intraday"]["wilson_95_pct"])

    def test_missing_sale_bar_does_not_create_an_estimated_change(self):
        data = observations()
        data["bars"][2 * 254]["received_at"] = data["sessions"][255]["open"]
        report = stop_fill_review(*replay(data, score="below_prior"))
        self.assertFalse(report["complete"])
        self.assertTrue(report["confirmed"]["complete"])
        missed = report["original"]
        for key in ("net_change", "return_change_pp", "max_drawdown_change_pp", "bridge"):
            self.assertIsNone(missed[key])
        self.assertTrue(missed["intraday"]["halt_reason"])
        self.assertIsNone(missed["standard"]["net"])

    def test_actual_session_invoice_and_quantity_determine_the_affected_sale(self):
        line = {"name": "ticket", "increment": .01, "fixed": 1}
        data = observations()
        data.update(cost_bps=0, charges={"version": 2, "buy": [line], "sell": [line],
                                         "session": [dict(line, name="daily", fixed=2)]})
        data["bars"][2 * 253]["low"] = 88
        base, stress, scenario = replay(data)
        review = stop_fill_review(base, stress, scenario)["original"]
        sale, = base.books["original"].sales
        self.assertEqual(sale["charges"], 4)
        self.assertEqual(review["bridge"]["direct"]["charges_change"], "0")
        expected = (Fraction(88) - Fraction("116.2")) * Fraction(".9995") * sale["exit_quantity"]
        self.assertEqual(Fraction(review["net_change"]), expected)

    def test_one_sided_interruption_keeps_the_known_result_without_paired_changes(self):
        data = observations(low=.001)
        data.update(cost_bps=0, charges={"version": 1, "buy": [],
                                         "sell": [{"name": "ticket", "increment": .01, "fixed": 1}]})
        base, stress, case = replay(data)
        case["stop_fill_review"] = stop_fill_review(base, stress, case)
        method = checked_stop_fill_review(case)["original"]
        self.assertTrue(method["standard"]["complete"])
        self.assertFalse(method["complete"])
        self.assertEqual(method["intraday"]["halt_reason"], "charges_exceed_proceeds")
        self.assertIsNone(method["bridge"])
        self.assertIsNone(method["net_change"])

    def test_downstream_resizing_and_replacement_are_separated_from_direct_fills(self):
        for lot in (1, 44):
            with self.subTest(lot=lot):
                data = observations(low=109)
                data["lot_size"] = lot
                base, stress, case = replay(data, signals=(252, 256, 257))
                before, after = base.books["original"], stress.books["original"]
                report = stop_fill_review(base, stress, case)["original"]
                bridge = report["bridge"]
                self.assertEqual(bridge["direct"]["count"], 1)
                self.assertEqual(bridge["resized"], int(lot == 1))
                self.assertEqual(bridge["other_shared"]["count"], int(lot == 1))
                self.assertEqual(bridge["removed"]["count"], int(lot == 44))
                self.assertEqual(bridge["added"]["count"], int(lot == 44))
                direct = Fraction(after.sales[0]["net_pnl"]) - Fraction(before.sales[0]["net_pnl"])
                downstream = Fraction(after.sales[1]["net_pnl"]) - Fraction(before.sales[1]["net_pnl"])
                self.assertEqual(Fraction(bridge["direct"]["net_change"]), direct)
                self.assertEqual(Fraction(bridge["downstream"]["net_change"]), downstream)
                self.assertEqual(Fraction(report["net_change"]), direct + downstream)

    def test_reject_changed_settings_missing_or_duplicate_stops_and_wrong_books(self):
        for change in (lambda p: p.settings.update(costs="doubled"), lambda p: setattr(p, "end", 268),
                       lambda p: setattr(p.books["original"], "intraday_stop", False),
                       lambda p: p.books.update(original=p.books["confirmed"]),
                       lambda p: p.books["confirmed"].stop_fills.clear(),
                       lambda p: p.books["confirmed"].sales.extend(p.books["confirmed"].sales)):
            base, stress, scenario = replay(observations())
            change(stress)
            with self.assertRaises(ValueError):
                stop_fill_review(base, stress, scenario)

    def test_digest_binds_both_ledgers_and_standard_scenario_without_detail(self):
        base, stress, scenario = replay(observations())
        scenario["stop_fill_review"] = stop_fill_review(base, stress, scenario)
        self.assertIs(checked_stop_fill_review(scenario), scenario["stop_fill_review"])
        for change in (lambda x: x.update(review="first_close"), lambda x: x.update(complete=False),
                       lambda x: x["confirmed"].update(ledger_id="0" * 64),
                       lambda x: x["original"].update(complete=False),
                       lambda x: x["stop_fill_review"]["original"]["intraday"].update(ledger_id="0" * 64),
                       lambda x: x["stop_fill_review"]["confirmed"]["bridge"].update(affected=0),
                       lambda x: x["stop_fill_review"].pop("digest")):
            edited = deepcopy(scenario)
            change(edited)
            with self.assertRaises(ValueError):
                checked_stop_fill_review(edited)
