"""Revisit only unchanged, individually viable research scenarios."""

import json
import unittest

from stock_pick_lab.picks import pick_stocks
from tests.test_levels import market_for
from tests.test_pick_affordability import _names
from tests.test_snapshot_diagnostics import population


def review(market, *, limit=2, **kwargs):
    return pick_stocks(market, affordable_first=True, limit=limit, **kwargs)


def reference(market, ticker, **kwargs):
    result = review(market, ticker=ticker, **kwargs)
    return result["affordability"]["slot_refs"][ticker]


class PickSlotTests(unittest.TestCase):
    def test_ranks_four_and_five_survive_expansion_in_screen_order(self):
        market = market_for(population(5))
        saved = [reference(market, k) for k in ("XNAS:F4", "XNAS:F3")]
        baseline = review(market, limit=3)
        held = review(market, limit=3, keep_slots=saved)
        self.assertEqual(_names(held), ["XNAS:007.A", "XNAS:F3", "XNAS:F4"])
        audit = held["affordability"]
        self.assertEqual([r["slot"] for r in audit["reviews"]], [1, None, None, 2, 3])
        self.assertEqual(audit["reasons"], {"reference_feasible": 3, "slot_limit": 2})
        self.assertEqual([r["original_rank"] for r in audit["slot_checks"]], [5, 4])
        self.assertEqual([r["slot"] for r in audit["slot_checks"]], [3, 2])
        self.assertTrue(all(r["reason"] == "retained" for r in audit["slot_checks"]))
        self.assertEqual(sorted(audit["slot_refs"]), sorted(_names(held)))
        self.assertEqual(held["matches"][0], baseline["matches"][0])
        self.assertEqual(review(market, limit=3), baseline)
        json.dumps(held, allow_nan=False)

    def test_added_competitors_and_a_later_rank_outside_review_page(self):
        ref = reference(market_for(population(10)), "XNAS:F9")
        now = review(market_for(population(51)), limit=1, keep_slots=[ref])
        self.assertEqual(_names(now), ["XNAS:F9"])
        self.assertEqual(now["affordability"]["slot_checks"], [
            {"ticker": "XNAS:F9", "original_rank": 51, "reason": "retained", "slot": 1}])
        self.assertEqual(now["affordability"]["reviews_omitted"], 1)
        self.assertEqual(now["affordability"]["slot_refs"], {"XNAS:F9": ref})
        self.assertFalse(any(row["shown"] for row in now["affordability"]["reviews"]))

    def test_scenario_change_does_not_transfer_priority(self):
        market = market_for(population(4))
        ref = reference(market, "XNAS:F3")
        for kwargs in ({"reward_risk": 3}, {"cost_bps": 11}, {"capital": 99999},
                       {"basis": "technical"}, {"gross_move_pct": 0.5}):
            with self.subTest(kwargs=kwargs):
                result = review(market, keep_slots=[ref], **kwargs)
                self.assertEqual(_names(result), ["XNAS:007.A", "XNAS:F1"])
                self.assertEqual(result["affordability"]["slot_checks"][0]["reason"], "changed")
        fresh = review(market, ticker="XNAS:F3", keep_slots=[ref], capital=99999)
        self.assertEqual(_names(fresh), ["XNAS:F3"])
        audit = fresh["affordability"]
        self.assertNotEqual(ref, audit["slot_refs"]["XNAS:F3"])
        self.assertEqual(audit["slot_checks"][0]["reason"], "changed")
        self.assertIsNone(audit["slot_checks"][0]["slot"])

    def test_whole_scenario_inputs_work_across_numeric_interfaces(self):
        market = market_for(population(2))
        key = "XNAS:F1"
        ref = reference(market, key, capital=100000, reward_risk=2, gross_move_pct=3)
        self.assertEqual(ref, reference(market, key, capital=100000.0, reward_risk=2.0, gross_move_pct=3.0))

    def test_expired_issuer_swap_ineligible_and_withdrawn(self):
        data = population(4)
        market = market_for(data)
        held = [reference(market, "XNAS:F3")]
        old = market.at(len(market.sessions) - 2).market()
        changed = population(4)
        for row in changed["listings"] + changed["bars"]:
            if row["ticker"] == "XNAS:F3":
                row["issuer"] = "REPLACEMENT"
        data["listings"][-1]["lot_size"] = 100
        for source, expected in ((old, "changed"), (market_for(changed), "changed"),
                                 (market_for(data), "ineligible"), (market_for(population(3)), "not_matched")):
            with self.subTest(expected=expected):
                report = review(source, keep_slots=held)
                self.assertNotIn("XNAS:F3", _names(report))
                check, = report["affordability"]["slot_checks"]
                self.assertEqual(check["reason"], expected)
                self.assertIsNone(check["slot"])
        excluded = review(market, keep_slots=held, direction="fall")
        self.assertEqual(excluded["matches"], [])
        self.assertEqual(excluded["affordability"]["slot_checks"][0]["reason"], "not_matched")

    def test_independent_checks_and_no_unfunded_reference(self):
        data = population(5)
        market = market_for(data)
        good, bad = [reference(market, k) for k in ("XNAS:F4", "XNAS:F3")]
        edited = bad[:-1] + ("0" if bad[-1] != "0" else "1")
        result = review(market, keep_slots=[edited, good])
        self.assertEqual(_names(result), ["XNAS:007.A", "XNAS:F4"])
        audit = result["affordability"]
        self.assertEqual([r["reason"] for r in audit["slot_checks"]], ["changed", "retained"])
        self.assertEqual(review(market, capital=1)["affordability"]["slot_refs"], {})
        self.assertFalse(audit["shared_capital"] or audit["trading_authority"])

    def test_reject_invalid_references_and_more_names_than_slots(self):
        market = market_for(population(2))
        a, b = [reference(market, k) for k in ("XNAS:007.A", "XNAS:F1")]
        for refs in (a, [None], [a, a], [True], ["oops"], ["!@" + "a" * 64], [a.upper()], [], [a, b]):
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                review(market, limit=1, keep_slots=refs)
        with self.assertRaises(ValueError):
            review(market, keep_slots=[a, a])
        with self.assertRaises(ValueError):
            pick_stocks(market, keep_slots=[a])
