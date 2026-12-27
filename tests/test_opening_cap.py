"""Independent fictional reservations at a close and alternative fills at the next open."""

import json
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.horizon_position import HorizonPosition
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_horizon_position import reserved, session
from tests.test_horizon_sale import action, bar, history


def run_case(view, indexes=(252,), *, cap=True, detail=5, funding=None, both=False, **kwargs):
    terms = {key: _terms(view, None, 100000, j) for j, key in enumerate(("normal", "doubled"), 1)}
    batches = {i: [dict(offer(view, i), refit="kept", **kwargs)] for i in indexes}
    lengths = {"swing": 15}
    if both:
        lengths["positional"] = 90
    return compare_accounts(view, indexes, dict.fromkeys(lengths, batches), lengths, terms, 100000,
                            funding or FundingOptions(), detail, set(), opening_cap=cap, recover_sales=True)


class OpeningPriceTests(unittest.TestCase):
    def test_inclusive_slipped_limit_does_not_charge_fees_twice_or_resize(self):
        for raw, status in ((100, "holding"), (99.99, "holding"), (100.00000000000001, "unfilled")):
            data = history()
            bar(data, 0, close=100.05)
            bar(data, 1, open=raw)
            view, args = reserved(data, levels=(Fraction(96), Fraction("108.15")))
            pos = HorizonPosition(*args, opening_cap=True)
            result = pos.advance(session(view, 1))
            self.assertEqual(result["status"], status)
            if status == "holding":
                self.assertEqual(result["quantity"], args[4]["quantity"])
                self.assertGreater(pos.cost, pos.buy_gross)
                self.assertLessEqual(pos.buy_gross, Decimal("100.05") * result["quantity"])
            else:
                self.assertEqual(result["reason"], "above_signal_close")
                self.assertEqual((pos.value, pos.cost, pos.proceeds), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, "opening"):
            HorizonPosition(*args, opening_cap=1)

    def test_price_band_and_locks_come_first_and_capacity_still_applies(self):
        for changes, reason in (({"open": 100.6}, "open_gap"), ({"open": 100.5}, "slipped_gap"),
                                ({"high": 100, "low": 100}, "entry_locked_or_limited"),
                                ({"open": 100, "volume": 5000}, "above_signal_close"),
                                ({"open": 99.8, "volume": 5000}, "entry_capacity")):
            data = history()
            bar(data, 1, **changes)
            view, args = reserved(data)
            p = HorizonPosition(*args, opening_cap=True)
            self.assertEqual(p.advance(session(view, 1))["reason"], reason)
            self.assertEqual(p.cost, 0)

    def test_cap_follows_the_signal_reference_through_ex_dates(self):
        for terms, price in (({"kind": "split", "numerator": 2, "denominator": 1}, 50),
                             ({"kind": "dividend", "amount": 1}, 99)):
            for discount in (0, .1):
                data = history()
                action(data, 1, **terms)
                bar(data, 1, open=price - discount, high=price + .2, low=price - .2, close=price)
                view, args = reserved(data)
                p = HorizonPosition(*args, opening_cap=True)
                mark = p.advance(session(view, 1))
                self.assertEqual(mark["reason"], "mark" if discount else "above_signal_close")
                self.assertEqual(p.distributions, 0)


class OpeningPathTests(unittest.TestCase):
    def test_disputed_split_after_a_sale_stops_the_next_valuation_without_repricing_the_past(self):
        data = fixture(count=270)
        data["bars"][506]["open"] = 125.05
        data["bars"][508].update(open=250, high=251, low=249, close=250)
        original = run_case(market(data, 254))
        data["actions"] = [{"kind": "split", "numerator": 1, "denominator": 2,
                            "ticker": "XNAS:007.A", "issuer": "CITY",
                            "ex_date": data["sessions"][254]["date"], "known_at": data["sessions"][255]["decision"]}]
        self.assertEqual(run_case(market(data, 254)), original)
        for case in run_case(market(data))["scenarios"]:
            for name in ("refit", "capped"):
                self.assertEqual(case[name]["halt"]["reason"], "disputed_sale_action")
                self.assertEqual(case[name]["halt"]["date"], data["sessions"][255]["date"])
                self.assertEqual(case[name]["last_valued"], data["sessions"][254]["date"])
                self.assertIsNone(case[name]["ending_cash"])
            self.assertIsNone(case["capped_vs_refit"])

    def test_offer_must_belong_to_its_original_signal_vintage(self):
        view = market(fixture(count=270))
        terms = {key: _terms(view, None, 100000, j) for j, key in enumerate(("normal", "doubled"), 1)}
        row = dict(offer(view, 252), refit="kept")
        later = dict(offer(view, 254), refit="kept")
        for edited in (later, dict(row, volume=row["volume"] + 1), dict(row, issuer="OTHER"),
                       dict(row, levels=later["levels"], stop=later["stop"], target=later["target"])):
            with self.assertRaisesRegex(ValueError, "signal"):
                compare_accounts(view, (252,), {"swing": {252: [edited]}}, {"swing": 15}, terms,
                                 100000, FundingOptions(), 0, set(), opening_cap=True)

    def test_lost_purchase_can_free_a_later_slot_without_rewriting_the_control(self):
        data = fixture(count=271)
        data["bars"][254 * 2].update(open=125.2)
        view = market(data)
        original = run_case(view, (252, 253), cap=False)
        report = run_case(view, (252, 253))
        hidden = run_case(view, (252, 253), detail=0)
        self.assertNotIn("opening_cap", original)
        self.assertNotEqual(report["comparison_id"], original["comparison_id"])
        self.assertEqual(report["comparison_id"], hidden["comparison_id"])
        self.assertTrue(report["opening_cap"])
        json.dumps(report, allow_nan=False)
        for c, old, short in zip(report["scenarios"], original["scenarios"], hidden["scenarios"], strict=True):
            self.assertEqual({k: c[k] for k in old}, old)
            self.assertEqual(c["refit"]["reasons"], {"duplicate_ticker": 1})
            self.assertEqual(c["capped"]["reasons"], {"above_signal_close": 1})
            delta = c["capped_vs_refit"]
            self.assertEqual(delta, short["capped_vs_refit"])
            self.assertEqual((delta["shared_before"]["completed"], delta["removed"]["completed"],
                              delta["added"]["completed"]), (0, 1, 1))
            self.assertEqual(delta["above_cap"], delta["removed"])
            self.assertEqual(delta["removed_by_reason"]["above_signal_close"]["count"], 1)
            self.assertEqual(delta["added_by_reason"]["duplicate_ticker"]["count"], 1)
            self.assertAlmostEqual(delta["net_change"], c["capped"]["ending_cash"] - c["refit"]["ending_cash"])
            self.assertEqual(c["capped_last_common_close"]["date"], c["due"])
            self.assertTrue(c["opening_audit"]["details"])
            self.assertFalse(short["opening_audit"]["details"])

    def test_cost_stress_explains_a_refusal_without_confusing_it_with_a_cap(self):
        data = fixture(count=270)
        # Falls inside the ordinary band after slippage but outside it under stress.
        data["bars"][506].update(open=125.73, high=126)
        first, second = run_case(market(data))["scenarios"]
        self.assertEqual(second["refit"]["reasons"], {"slipped_gap": 1})
        self.assertEqual(first["refit"]["sales"]["completed"], 1)
        effect = first["refit_cost_stress"]
        self.assertEqual(effect["removed_by_reason"]["slipped_gap"]["count"], 1)
        self.assertAlmostEqual(effect["removed_by_reason"]["slipped_gap"]["net_change"], -effect["fixed_net"])
        self.assertAlmostEqual(effect["fixed_net"] + effect["remaining_effect"], effect["doubled_net"])
        self.assertEqual(first["capped_vs_refit"]["checks"]["positive_net"], False)
        self.assertIsNone(first["capped_vs_refit"]["checks"]["no_lower_rise_rate"])

    def test_no_full_comparison_when_an_account_is_unresolved_or_immature(self):
        data = fixture(count=270)
        data["bars"][2 * 255]["received_at"] = data["sessions"][256]["open"]
        for view in (market(data), market(data, 253)):
            for case in run_case(view)["scenarios"]:
                self.assertIsNone(case["capped_vs_refit"])
                self.assertIsNone(case["opening_audit"])
                if case["costs"] == "normal":
                    self.assertIsNone(case["refit_cost_stress"])

    def test_grid_has_independent_cohorts_and_controls(self):
        data = fixture(count=345)
        view = market(data)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "notices.json"
            header = {k: data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(header, format=1, notices=[])))
            options = FundingOptions(notices=path, split_on=view.sessions[253], grid=True)
            report = run_case(view, (252, 253), funding=options, both=True)
        self.assertEqual(len(report["scenarios"]), 96)
        for case in report["scenarios"]:
            self.assertEqual(case["capped"]["reserved"], 1)
            self.assertEqual(case["capped"]["unfilled"], 1)
            self.assertEqual(case["refit"]["sales"]["completed"], 1)
            self.assertEqual(case["capped_vs_refit"]["above_cap"]["completed"], 1)
            self.assertEqual(case["opening_audit"]["offers"], 1)
        self.assertEqual(sum(c["allocation"] == "rank" for c in report["scenarios"]), 32)
