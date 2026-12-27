"""Joint funding on fictional prices, reservations and settled distributions."""

import json
import unittest
from copy import deepcopy
from math import nextafter

from stock_pick_lab import funding
from tests.test_evidence import fixture
from tests.test_funding import book, market_for, score

_PRIOR = {"profit_prior": .4, "sale_rise_prior": .7}
_COSTS = ("normal", "doubled")


def audit(market, schedule, **kwargs):
    return funding.audit_funding(market, schedule, capital=100000, reference=_PRIOR, joint=True, **kwargs)


def four_listings():
    data = fixture()
    listing = data["listings"][0]
    prices = [bar for bar in data["bars"] if bar["ticker"] == listing["ticker"]]
    for name in "BCD":
        identity = {"ticker": f"XNAS:{name}", "issuer": name}
        data["listings"].append({**listing, **identity})
        data["bars"].extend({**b, **identity} for b in prices)
    # Each stock has identical prices. The first funded position blocks the rest
    # through correlation, so this tests the point at which each filter is applied.
    scores = {listing["ticker"]: score(.4, .9), "XNAS:B": score(.8, .6),
              "XNAS:C": score(.5, .5), "XNAS:D": score(.99, 1)}
    return data, scores


class JointFundingTests(unittest.TestCase):
    def test_exact_boundaries_and_optional_flag(self):
        for p, q, expected in (
                (None, None, "missing_both"), (None, .1, "missing_profit"), (.9, None, "missing_sale_rise"),
                (.4, .8, "at_prior"), (nextafter(.4, 0), .8, "below_prior"),
                (nextafter(.4, 1), .5, "kept"), (.5, .5, "kept"),
                (.45, nextafter(.5, 0), "below_half"), (nextafter(.5, 1), .5, "profit_above_sale_rise")):
            with self.subTest(p=p, q=q):
                self.assertEqual(funding.joint_verdict(p, q, .4), expected)
        for args in ((True, .9, .4), (.5, .9, None), (.5, float("nan"), .4), (None, 2, .4)):
            with self.assertRaises(ValueError):
                funding.joint_verdict(*args)
        with self.assertRaises(ValueError):
            funding.audit_funding(market_for(fixture()), {}, capital=100000, reference=_PRIOR, joint=1)

    def test_explicit_rule_preserves_baselines_and_distinguishes_exclusion_counts(self):
        market = market_for(fixture(count=250))
        pairs = [(None, None), (None, .6), (.7, None), (.2, .7), (.4, .4),
                 (.45, .49), (.7, .6), (.5, .5), (.41, .9), (.6, .48)]
        schedule = {market.sessions[199 + 5 * i]: {"XNAS:007.A": score(p, q)}
                    for i, (p, q) in enumerate(pairs)}
        original = deepcopy(schedule)
        default = funding.audit_funding(market, schedule, capital=100000, reference=_PRIOR)
        enabled = audit(market, schedule)
        study = enabled.pop("joint")
        self.assertEqual(json.dumps(enabled, allow_nan=False), json.dumps(default, allow_nan=False))
        self.assertEqual(original, schedule)
        self.assertFalse(study["verified_accuracy"] or study["automatic_promotion"])
        counts = study["coverage"]
        self.assertEqual(counts["verdicts"], {
            "missing_both": 1, "missing_profit": 1, "missing_sale_rise": 1, "below_prior": 1,
            "at_prior": 1, "below_half": 2, "profit_above_sale_rise": 1, "kept": 2})
        self.assertEqual((counts["original_offers"], counts["missing_offers"], counts["survivors"]), (10, 0, 2))
        self.assertEqual((counts["profit_prior_ties"], counts["sale_half_ties"], counts["equal_scores"],
                          counts["profit_above_sale_rise"]), (1, 1, 2, 2))
        for cost in _COSTS:
            case = study[cost]
            self.assertEqual(case["account"]["selected"], 2)
            self.assertEqual(case["sales"]["completed"], 2)
            for baseline in ("original", "filtered"):
                comparison = case["vs_" + baseline]
                self.assertEqual(comparison["matched"]["matched_windows"], 10)
                self.assertEqual(comparison["paired"]["missing"], 0)
                self.assertEqual(comparison["common_horizon"]["baseline"]["name"], baseline)
                self.assertTrue(comparison["reconciliation"]["complete"])
                self.assertAlmostEqual(comparison["reconciliation"]["bridge"]["net_effect"],
                                       case["account"]["ending_cash"] - default[cost][baseline]["ending_cash"])

    def test_fund_in_rank_order_before_sizing_and_never_substitute_rank_four(self):
        data, scores = four_listings()
        market = market_for(data)
        schedule = {market.sessions[199]: scores}
        trial = audit(market, schedule)
        for cost in _COSTS:
            joint = trial["joint"][cost]
            self.assertEqual(trial[cost]["sales"]["original"]["best_listing"]["issuer"], "CITY")
            self.assertEqual(trial[cost]["sales"]["filtered"]["best_listing"]["issuer"], "B")
            self.assertEqual(joint["sales"]["best_listing"]["issuer"], "C")
            for base in ("vs_original", "vs_filtered"):
                bridge = joint[base]["reconciliation"]["bridge"]
                self.assertEqual([bridge[name]["count"] for name in ("shared", "added", "omitted")], [0, 1, 1])
        scores["XNAS:C"] = score(.5, .49)
        result = audit(market, schedule)["joint"]
        self.assertEqual(result["coverage"]["survivors"], 0)
        self.assertEqual(result["normal"]["account"]["ending_cash"], 100000)

    def test_dividend_can_make_an_excluded_pair_profitable_without_a_sale_rise(self):
        data = fixture()
        days = data["sessions"]
        data["actions"] = [{
            "ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": 1,
            "known_at": days[200]["decision"], "ex_date": days[201]["date"],
            "pay_date": days[204]["date"], "settled_at": days[204]["close"],
        }]
        for bar in data["bars"][2 * 201::2]:
            for key in ("open", "high", "low", "close"):
                bar[key] -= 1
        market = market_for(data)
        trial = audit(market, {market.sessions[199]: {"XNAS:007.A": score(.8, .6)}})
        original = trial["normal"]["sales"]["original"]
        self.assertEqual((original["wins"], original["sale_rises"]), (1, 0))
        self.assertEqual(trial["joint"]["coverage"]["verdicts"]["profit_above_sale_rise"], 1)
        self.assertLess(trial["joint"]["normal"]["vs_filtered"]["common_horizon"]["full_net_difference"], 0)
        self.assertIn("dividend", str(trial["joint"]["limitations"]).lower())

    def test_unknown_control_does_not_hide_known_pair_or_restore_missing_cash(self):
        data, scores = four_listings()
        data["bars"][2 * 204]["volume"] = 1  # Only original is unable to sell.
        market = market_for(data)
        trial = audit(market, {market.sessions[199]: scores})["joint"]
        for cost in _COSTS:
            comparison = trial[cost]["vs_original"]
            self.assertIsNone(comparison["reconciliation"])
            self.assertIsNone(comparison["paired"]["mean_excess"])
            self.assertIsNone(comparison["common_horizon"]["full_net_difference"])
            self.assertTrue(trial[cost]["vs_filtered"]["reconciliation"]["complete"])
        data["bars"][2 * 204]["volume"] = 300000
        sale = next(b for b in data["bars"] if b["issuer"] == "C" and b["date"] == data["sessions"][-1]["date"])
        sale["volume"] = 1
        market = market_for(data)
        trial = audit(market, {market.sessions[199]: scores})
        self.assertFalse(trial["blocked_by"])
        self.assertTrue(trial["joint"]["blocked_by"])
        self.assertIsNone(trial["joint"]["normal"]["account"]["ending_cash"])

    def test_daily_overlap_pending_gap_and_shared_prefix_boundary(self):
        market = market_for(fixture(count=215))
        days = market.sessions
        schedule = book(market, *range(199, 215))
        schedule[days[201]] = schedule[days[204]] = schedule[days[214]] = None
        trial = audit(market, schedule, open_dates={days[214]})
        self.assertEqual(trial["coverage"]["open_dates"], [days[214].isoformat()])
        result = trial["joint"]
        self.assertIn("missing_mature_reservation", result["blocked_by"])
        self.assertEqual(result["coverage"]["missing_offers"], 1)
        self.assertEqual(result["coverage"]["survivors"], 2)
        for cost in _COSTS:
            self.assertIsNone(result[cost]["account"]["ending_cash"])
            for name in ("vs_filtered", "vs_original"):
                comparison = result[cost][name]
                self.assertEqual(comparison["matched"]["matched_windows"], 1)
                self.assertEqual(comparison["paired"]["missing"], 2)
                self.assertEqual(comparison["reconciliation"]["through"], days[204].isoformat())
                self.assertEqual(comparison["reconciliation"]["bridge"]["shared"]["count"], 1)
                self.assertFalse(comparison["reconciliation"]["complete"])

    def test_empty_pending_cost_and_decision_gaps_never_create_performance(self):
        data = fixture()
        market = market_for(data)
        for schedule in ({}, book(market, 200)):
            result = audit(market, schedule)["joint"]
            self.assertIn("no_mature_windows", result["blocked_by"])
            self.assertIsNone(result["normal"])
            self.assertEqual(sum(result["coverage"]["verdicts"].values()), 0)
        data.pop("cost_bps")
        result = audit(market_for(data), book(market, 199))["joint"]
        self.assertIn("missing_cost_assumptions", result["blocked_by"])
        self.assertIsNone(result["doubled"])
        data["cost_bps"] = 10
        data["sessions"][199].pop("actions_reviewed_at")
        market = market_for(data)
        result = audit(market, book(market, 199))["joint"]
        self.assertIn("incomplete_decision_coverage", result["blocked_by"])
        self.assertEqual(result["normal"]["account"]["selected"], 0)
