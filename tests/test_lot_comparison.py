"""Synthetic funded replays of a one-lot sensitivity check on unchanged offers."""

import unittest
from decimal import Decimal

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, _Pair, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_horizon_sale import action, bar, history, inputs
from tests.test_spacing_funding import vote


def compare(data, offers, *, multiple=1, detail=12, review=True):
    view, source, _, _, terms, initial, levels = inputs(data, multiple=multiple, capital=100000)
    source.update(rank=1, levels=levels, expected_gross=.05, original="kept", score="kept")
    batch = {199 + offset: [dict(source, **changes)] for offset, changes in enumerate(offers)}
    days = view.sessions
    pair = _Pair(days, "all", tuple(batch), "swing", 15, "normal" if multiple == 1 else "doubled",
                 terms, Decimal(initial), ("rank", "standard", "none"), {}, detail,
                 ("original", "confirmed"), None, days[199].year, order_review=review)
    for i in range(199, pair.end + 1):
        pair.step(i, view.at(i).market(), batch, days[i + 1:i + 16], set(), {})
    return pair.report()


def replacement(*, capacity=100000, **kwargs):
    # At a 1% forecast one share exactly covers this ticket. Two shares pass
    # the ordinary hurdle but fail the additional test. Three pass both.
    ticket = {"name": "ticket", "increment": 1e-7, "fixed": .8950025}
    data = history(16, cost_bps=0, charges={"version": 1, "buy": [], "sell": [ticket]})
    bar(data, 0, volume=200)
    bar(data, 1, volume=300)
    bar(data, 2, low=95, volume=capacity)
    offers = [{"volume": 200, "expected_gross": .01, "score": "below_prior"}, {"volume": 300, "expected_gross": .01}]
    return compare(data, offers, **kwargs)


class LotComparisonTests(unittest.TestCase):
    def test_single_lot_sale_has_no_replacement_and_does_not_change_the_control(self):
        data = history()
        bar(data, 0, volume=100)
        bar(data, 1, low=95)
        offers = [{"volume": 100}]
        baseline = compare(data, offers, review=False)
        self.assertNotIn("lot_comparison", baseline)
        case = compare(data, offers)
        self.assertEqual(case["original"], baseline["original"])
        self.assertEqual(case["original"]["sales"]["completed"], 1)
        self.assertEqual(set(case["lot_comparison"]), {"original", "confirmed"})
        row = case["lot_comparison"]["original"]
        self.assertTrue(row["filtered"]["complete"])
        self.assertEqual(row["filtered"]["ending_cash"], 100000)
        self.assertEqual(row["filtered"]["sales"]["completed"], 0)
        self.assertEqual(row["filtered_review"]["quantity_veto"], 1)
        effect = row["effect"]
        self.assertEqual(effect["net_change"], effect["removed_only"])
        self.assertGreater(Decimal(effect["removed_only"]), 0)
        self.assertEqual(Decimal(effect["subsequent_change"]), 0)
        self.assertEqual(effect["drawdown_change_pp"], -case["original"]["max_drawdown_pct"])

    def test_removing_a_loss_can_make_the_account_worse_when_the_next_offer_fills(self):
        for multiple, loss, replacement_loss in ((1, "9.0910025", "13.1890025"), (2, "10.182005", "14.378005")):
            with self.subTest(costs=multiple):
                case = replacement(multiple=multiple)
                control = replacement(multiple=multiple, review=False)
                for name in ("original", "confirmed"):
                    self.assertEqual(case[name], control[name])
                self.assertEqual(case["original"]["reasons"], {"duplicate_ticker": 1})
                self.assertEqual(case["order_review"]["original"]["reserved_shares"], 2)
                row = case["lot_comparison"]["original"]
                review = row["filtered_review"]
                self.assertEqual((review["quantity_veto"], review["reserved_shares"]), (1, 3))
                self.assertEqual(review["opening"]["filled_shares"], 3)
                self.assertEqual(row["filtered"]["ending_cash"], case["confirmed"]["ending_cash"])
                effect = row["effect"]
                for key in ("removed_only", "subsequent_change", "net_change"):
                    self.assertIsInstance(effect[key], str)
                self.assertEqual(Decimal(effect["removed_only"]), Decimal(loss))
                self.assertEqual(Decimal(effect["subsequent_change"]), -Decimal(replacement_loss))
                self.assertEqual(Decimal(effect["net_change"]), Decimal(loss) - Decimal(replacement_loss))
                self.assertAlmostEqual(effect["drawdown_change_pp"], (float(replacement_loss) - float(loss)) / 1000)
                # This account rejected the first offer before sizing and already funded the second.
                confirmed = case["lot_comparison"]["confirmed"]
                self.assertEqual(confirmed["filtered_review"]["quantity_veto"], 0)
                self.assertEqual(confirmed["filtered"]["ledger_id"], case["confirmed"]["ledger_id"])
                self.assertEqual(Decimal(confirmed["effect"]["net_change"]), 0)

    def test_comparison_does_not_depend_on_visible_order_or_sale_details(self):
        full, hidden = replacement(), replacement(detail=0)
        for name, row in hidden["lot_comparison"].items():
            other = full["lot_comparison"][name]
            self.assertEqual(row["filtered"]["last_events"], [])
            self.assertEqual(row["filtered_review"]["details"], [])
            self.assertEqual(row["filtered"]["ledger_id"], other["filtered"]["ledger_id"])
            self.assertEqual(row["effect"], other["effect"])
            self.assertEqual(row["digest"], other["digest"])
        self.assertNotEqual(hidden["lot_comparison"]["original"]["digest"],
                            replacement(detail=0, multiple=2)["lot_comparison"]["original"]["digest"])

    def test_either_side_can_be_unresolved_without_halting_the_other(self):
        data = history()
        bar(data, 0, volume=100)
        del data["bars"][400]
        case = compare(data, [{"volume": 100}])
        row = case["lot_comparison"]["original"]
        self.assertEqual(case["original"]["halt"]["reason"], "missing_session")
        self.assertTrue(row["filtered"]["complete"])
        self.assertIsNone(row["effect"])

        # Day two can settle the control. The later purchase consumes all
        # the available volume and cannot liquidate at the same day's stop.
        case = replacement(capacity=300)
        row = case["lot_comparison"]["original"]
        self.assertTrue(case["original"]["complete"])
        self.assertEqual(row["filtered"]["halt"]["reason"], "exit_capacity_or_limit")
        self.assertIsNone(row["effect"])

    def test_unfilled_reservation_has_no_realized_pnl_to_remove(self):
        data = history()
        bar(data, 0, volume=100)
        bar(data, 1, volume=1)
        case = compare(data, [{"volume": 100}])
        self.assertEqual(case["original"]["unfilled"], 1)
        row = case["lot_comparison"]["original"]
        self.assertEqual(row["filtered_review"]["quantity_veto"], 1)
        for key in ("removed_only", "subsequent_change", "net_change"):
            self.assertEqual(Decimal(row["effect"][key]), 0)

    def test_settled_dividend_can_make_a_removed_sale_profitable_below_display_precision(self):
        data = history()
        bar(data, 0, volume=100)
        payment = data["sessions"][201]
        # A flat price costs 0.30 in charges and slippage for this one share.
        action(data, 2, kind="dividend", amount=.300000000000001,
               pay_date=payment["date"], settled_at=payment["close"])
        case = compare(data, [{"volume": 100}], detail=0)
        row = case["lot_comparison"]["original"]
        self.assertEqual(case["original"]["ending_cash"], row["filtered"]["ending_cash"])
        self.assertEqual(case["original"]["sales"]["wins"], 1)
        self.assertEqual(case["original"]["sales"]["sale_rises"], 0)
        self.assertEqual(row["effect"]["net_change"], "-0.000000000000001")
        self.assertEqual(row["effect"]["removed_only"], row["effect"]["net_change"])
        self.assertEqual(Decimal(row["effect"]["subsequent_change"]), 0)

    def test_public_funded_spacing_replays_only_the_three_selected_books(self):
        data = fixture(count=269)
        for day in data["bars"][:505:2]:
            day["volume"] = 100
        view = market(data)
        offers = {"swing": {252: [vote(view, 252, refit=True, spaced=False)]}}
        terms = {name: _terms(view, None, 100000, i) for i, name in enumerate(("normal", "doubled"), 1)}
        result = compare_accounts(view, (252,), offers, {"swing": 15}, terms, 100000, FundingOptions(),
                                  0, set(), training_spacing=True, order_review=True)
        self.assertEqual(len(result["scenarios"]), 2)
        for case in result["scenarios"]:
            self.assertTrue({"refit", "delayed"} <= case["order_review"].keys())
            rows = case["lot_comparison"]
            self.assertEqual(set(rows), {"original", "confirmed", "spaced"})
            self.assertEqual(rows["original"]["filtered_review"]["quantity_veto"], 1)
            self.assertEqual(rows["spaced"]["filtered_review"]["quantity_veto"], 0)
            self.assertEqual(rows["spaced"]["filtered"]["reasons"], {"spaced_veto": 1})
            self.assertEqual(Decimal(rows["spaced"]["effect"]["net_change"]), 0)
