"""Synthetic checks of the funded comparison on the original ranked offers."""

import json
import unittest
from copy import deepcopy
from datetime import date
from math import nextafter

from stock_pick_lab.economics import compare_strategies
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.funding import audit_funding
from tests.test_evidence import fixture


def market_for(data):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()


def score(profit, sale=.8):
    return {"profit_probability": profit, "sale_rise_probability": sale}


def book(market, *indexes):
    return {market.sessions[i]: {r["ticker"]: score(.8) for r in market.candidates(i)
                                if r["status"] == "WATCH"} for i in indexes}


def audit(market, schedule, **prior):
    return audit_funding(market, schedule, capital=100000,
                         reference={"profit_prior": .6, "sale_rise_prior": .5, **prior})


class FundingTests(unittest.TestCase):
    def test_parity_in_two_cost_paths_and_no_action_from_sale_prediction(self):
        for profile in (("NSE", "Asia/Kolkata", "INR"), ("XLON", "Europe/London", "GBP")):
            with self.subTest(profile=profile):
                data = fixture(*profile, count=210, lot_size=10)
                market = market_for(data)
                schedule = book(market, 199, 204)
                for row in schedule.values():
                    next(iter(row.values()))["sale_rise_probability"] = 0
                before = deepcopy(schedule)
                report = audit(market, schedule)
                json.dumps(report, allow_nan=False)
                self.assertEqual(before, schedule)
                self.assertFalse(report["verified_accuracy"] or report["automatic_promotion"])
                baseline = compare_strategies(market)
                for name in ("normal", "doubled"):
                    case = report[name]
                    self.assertEqual(case["original"], baseline[name]["shared_cash"])
                    self.assertEqual(case["original"], case["filtered"])
                    self.assertEqual(case["benchmark"], baseline[name]["benchmark"])
                    self.assertEqual(case["cash"]["total_return_pct"], 0)
                    self.assertEqual(case["paired"]["filtered_vs_original"]["mean_excess"], 0)
                    self.assertEqual(case["sales"]["original"]["completed"], 2)
                    self.assertEqual(case["reconciliation"]["bridge"]["shared"]["count"], 2)
                self.assertEqual(report["normal"]["sales"]["filtered"]["wins"], 2)
                self.assertEqual(report["doubled"]["sales"]["filtered"]["wins"], 0)

    def test_strict_profit_hurdle_before_reservations_and_no_fourth_stock(self):
        data = fixture()
        stock = data["listings"][0]
        prices = [b for b in data["bars"] if b["ticker"] == stock["ticker"]]
        for letter in "BCD":
            identity = {"ticker": f"XNAS:{letter}", "issuer": letter}
            data["listings"].append({**stock, **identity})
            data["bars"].extend({**b, **identity} for b in prices)
        market = market_for(data)
        day = market.sessions[199]
        # All four histories are identical. Funding A in the control blocks B through correlation.
        scores = {stock["ticker"]: score(.6), "XNAS:B": score(nextafter(.6, 1), None),
                  "XNAS:C": score(None), "XNAS:D": score(1)}
        report = audit(market, {day: scores})
        coverage, case = report["coverage"], report["normal"]
        self.assertEqual((coverage["original_offers"], coverage["filtered_offers"]), (3, 1))
        self.assertEqual((coverage["abstained"], coverage["at_or_below_prior"]), (1, 1))
        self.assertEqual(case["original"]["completed"], 1)
        self.assertEqual(case["filtered"]["completed"], 1)
        bridge = case["reconciliation"]["bridge"]
        self.assertEqual([bridge[k]["count"] for k in ("shared", "omitted", "added")], [0, 1, 1])
        scores["XNAS:B"] = score(.6)
        filtered = audit(market, {day: scores})["normal"]["filtered"]
        self.assertEqual((filtered["selected"], filtered["ending_cash"]), (0, 100000))

    def test_daily_overlap_does_not_slide_past_a_missed_reservation(self):
        market = market_for(fixture(count=215))
        schedule = book(market, *range(199, 215))
        days = market.sessions
        schedule[days[200]] = None  # Outside the funded timetable.
        self.assertEqual(audit(market, schedule)["normal"]["common_horizon"]["status"], "complete")
        schedule[days[204]] = None
        report = audit(market, dict(reversed(schedule.items())))
        coverage = report["coverage"]
        self.assertEqual(coverage["disjoint_dates"], [days[i].isoformat() for i in range(199, 215, 5)])
        self.assertEqual((coverage["scheduled"], coverage["overlapping"]), (16, 12))
        self.assertEqual((coverage["disjoint"], coverage["mature"], coverage["pending"]), (4, 3, 1))
        self.assertEqual(coverage["missing_mature_dates"], [days[204].isoformat()])
        self.assertEqual(len(coverage["missing_dates"]), 2)
        self.assertEqual(coverage["pending_dates"], [days[214].isoformat()])
        for cost in ("normal", "doubled"):
            case = report[cost]
            self.assertEqual(case["original"]["completed"], 3)
            self.assertIsNone(case["filtered"]["ending_cash"])
            self.assertIsNone(case["filtered"]["total_return_pct"])
            self.assertIsNone(case["common_horizon"]["full_net_difference"])
            self.assertEqual(case["common_horizon"]["last_common_end"], days[204].isoformat())
            self.assertEqual(case["paired"]["filtered_vs_original"]["missing"], 2)
            self.assertIsNone(case["paired"]["filtered_vs_original"]["mean_excess"])
            self.assertEqual(case["reconciliation"]["windows"], 1)
            self.assertFalse(case["reconciliation"]["complete"])
            self.assertEqual(case["reconciliation"]["bridge"]["shared"]["count"], 1)

    def test_unknown_sale_never_infers_the_value_of_retaining_cash(self):
        data = fixture(count=210)
        data["bars"][2 * 209]["volume"] = 1
        data["bars"].pop()  # Missing last benchmark mark.
        market = market_for(data)
        schedule = book(market, 199, 204)
        schedule[market.sessions[204]]["XNAS:007.A"] = score(.1)
        case = audit(market, schedule)["normal"]
        self.assertEqual(case["original"]["halt"], "unknown_exposure")
        self.assertIsNotNone(case["filtered"]["ending_cash"])
        self.assertEqual(case["common_horizon"]["first_unknown"], ["original"])
        self.assertIsNone(case["benchmark"]["total_return_pct"])
        self.assertIsNone(case["paired"]["filtered_vs_benchmark"]["mean_excess"])
        self.assertIsNone(case["common_horizon"]["full_net_difference"])
        self.assertEqual(case["reconciliation"]["bridge"]["net_effect"], 0)

    def test_missed_sales_and_explicit_classifier_abstentions_stay_separate(self):
        market = market_for(fixture(count=215))
        schedule = book(market, 199, 204, 209)
        schedule[market.sessions[204]] = None
        schedule[market.sessions[209]]["XNAS:007.A"] = score(None, .75)
        report = audit(market, schedule)
        for cost in ("normal", "doubled"):
            case = report[cost]
            original, filtered = case["sales"]["original"], case["sales"]["filtered"]
            self.assertEqual(original["completed"], 3)
            self.assertEqual((original["profit"]["missing"], original["profit"]["abstained"]), (1, 1))
            self.assertEqual((original["sale_rise"]["missing"], original["sale_rise"]["abstained"]), (1, 0))
            self.assertEqual(original["profit"]["coverage"], 1 / 3)
            self.assertEqual(original["sale_rise"]["coverage"], 2 / 3)
            for name in ("profit", "sale_rise"):
                self.assertEqual(filtered[name]["missing"], 0)
                for sales in (original, filtered):
                    counts = sales[name]
                    self.assertEqual(counts["scored"] + counts["abstained"] + counts["missing"],
                                     sales["completed"])

    def test_late_price_cannot_repair_funded_sales(self):
        data = fixture(count=210)
        data["bars"][2 * 203]["received_at"] = data["sessions"][205]["decision"]
        market = market_for(data)
        result = audit(market, book(market, 199, 204))
        for cost in ("normal", "doubled"):
            case = result[cost]
            self.assertEqual(case["common_horizon"]["first_unknown"], ["original", "filtered"])
            self.assertIsNone(case["reconciliation"])
            self.assertEqual(case["sales"]["original"]["completed"], 0)
            self.assertIsNone(case["paired"]["original_vs_cash"]["mean_excess"])

    def test_late_benchmark_correction_cannot_move_a_funded_comparison(self):
        data = fixture(count=210)
        market = market_for(data)
        schedule = book(market, 199)
        expected = audit(market, schedule)
        original = data["bars"][2 * 204 + 1]
        self.assertEqual(original["ticker"], data["benchmark"])
        data["bars"].append(dict(original, revision=1, close=180, high=181,
                                 received_at=data["sessions"][205]["decision"]))
        updated = market_for(data)
        self.assertEqual(updated.series[market.benchmark][market.sessions[204]].close, 180)
        self.assertEqual(audit(updated, schedule), expected)
        data["bars"].pop()
        original["received_at"] = data["sessions"][205]["decision"]
        result = audit(market_for(data), schedule)
        self.assertIsNone(result["normal"]["benchmark"]["total_return_pct"])
        self.assertIn("incomplete_doubled_benchmark", result["blocked_by"])

    def test_predeclared_eligibility_and_costs_are_replayed_independently(self):
        data = fixture(count=210)
        del data["cost_bps"]
        data["charges"] = {"version": 1, "buy": [{"name": "buy_fee", "fixed": 80, "increment": .01}],
                           "sell": [{"name": "sell_fee", "fixed": 1, "increment": .01}]}
        market = market_for(data)
        schedule = book(market, 199, 204)
        schedule[market.sessions[199]]["XNAS:007.A"] = score(.4)
        result = audit(market, schedule)
        baseline = compare_strategies(market)
        for cost in ("normal", "doubled"):
            case = result[cost]
            self.assertEqual(case["original"], baseline[cost]["shared_cash"])
            self.assertEqual(case["benchmark"], baseline[cost]["benchmark"])
            self.assertAlmostEqual(case["reconciliation"]["bridge"]["net_effect"],
                                   case["filtered"]["ending_cash"] - case["original"]["ending_cash"])
        self.assertNotEqual(result["normal"]["original"]["max_entry_exposure_pct"],
                            result["doubled"]["original"]["max_entry_exposure_pct"])

    def test_empty_pending_missing_and_unpriced_windows_have_no_invented_results(self):
        data = fixture()
        market = market_for(data)
        for empty in ({}, book(market, 200)):
            result = audit(market, empty)
            self.assertIsNone(result["normal"])
            self.assertEqual(result["coverage"]["mature"], 0)
        missed = audit(market, {market.sessions[199]: None})["normal"]
        self.assertIsNone(missed["filtered"]["ending_cash"])
        self.assertIsNone(missed["reconciliation"])
        del data["cost_bps"]
        unknown = audit(market_for(data), book(market, 199))
        self.assertIn("missing_cost_assumptions", unknown["blocked_by"])
        self.assertIsNone(unknown["doubled"])

    def test_open_reservations_stay_pending_even_on_overlapping_daily_dates(self):
        data = fixture()
        data["bars"].pop(-2)
        market = market_for(data)
        day = market.as_of
        prior = {"profit_prior": .6, "sale_rise_prior": .5}
        schedule = {**book(market, 199), day: None}
        pending = audit_funding(market, schedule, capital=100000, reference=prior, open_dates={day})
        self.assertEqual(pending["coverage"]["open_dates"], [day.isoformat()])
        self.assertEqual(pending["coverage"]["missing_dates"], [])
        self.assertEqual(pending["coverage"]["pending"], 1)
        self.assertEqual(pending["decision_coverage"]["open_dates_with_gaps"], 1)
        self.assertEqual(pending["decision_coverage"]["missed_dates_with_gaps"], 0)
        overlap = {**book(market, 203), day: None}
        daily = audit_funding(market, overlap, capital=100000, reference=prior, open_dates={day})
        self.assertEqual(daily["coverage"]["pending_scheduled"], 2)
        self.assertEqual(daily["coverage"]["missing_dates"], [])
        self.assertEqual(daily["coverage"]["open_dates"], [day.isoformat()])
        for bad, when in ((schedule, market.sessions[199]), (book(market, 204), day),
                          ({}, day), ({market.sessions[199]: None}, market.sessions[199])):
            with self.assertRaises(ValueError):
                audit_funding(market, bad, capital=100000, reference=prior, open_dates={when})

    def test_rejects_invalid_clocks_scores_and_changed_populations_even_on_overlaps(self):
        market = market_for(fixture())
        first, second = market.sessions[199:201]
        for row in ({}, {"XNAS:A": score(.8)}, {"XNAS:007.A": score(False)},
                    {"XNAS:007.A": score(.8, float("nan"))}, {"XNAS:007.A": score(-.1)},
                    {"XNAS:007.A": {"profit_probability": .8}}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                audit(market, {**book(market, 199), second: row})
        for invalid in ({first.isoformat(): None}, {date.max: None}, book(market, 199, 201)):
            with self.assertRaises(ValueError):
                audit(market, invalid)
        with self.assertRaises(ValueError):
            audit(market, book(market, 199), profit_prior=True)
