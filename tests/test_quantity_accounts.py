"""Closing proposals and independently repriced simulated fills on synthetic histories."""

import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_allocation import allocate
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_allocation import holding
from tests.test_horizon_allocation import market as several
from tests.test_horizon_allocation import offer as stock
from tests.test_horizon_funding import market, offer


class Pool:
    def __init__(self, normal=Fraction(3, 4), doubled=Fraction(2, 3)):
        self.votes = {1: normal, 2: doubled}
        self.seen = []

    def estimate(self, name, day, close, quantity, terms, rise):
        self.seen.append((name, day, close, quantity, terms.multiple, rise))
        probability = self.votes[terms.multiple]
        return SimpleNamespace(probability=probability, report=lambda: {
            "quantity": quantity, "cost_multiple": terms.multiple, "signal_date": str(day),
            "probability": float(probability) if probability is not None else None,
        })


def row(view, i, **extra):
    return dict(offer(view, i), refit="kept",
                quantity_inputs={"prior": Decimal(".5"), "sale_rise": Decimal(".8"), "profit": Decimal(".6")}) | extra


def compare(view, rows, pools, *, options=None, periods=None, detail=0, schedule=None):
    periods = periods or {"swing": 15}
    costs = {name: _terms(view, None, 100000, i) for i, name in enumerate(("normal", "doubled"), 1)}
    return compare_accounts(view, schedule or tuple(rows), dict.fromkeys(periods, rows), periods, costs,
                            100000, options or FundingOptions(), detail, set(), recover_sales=pools is None,
                            quantity_pools=pools)


class QuantityAccountTests(TestCase):
    def setUp(self):
        self.data = fixture(count=283)
        self.view = market(self.data)
        self.rows = {252: [row(self.view, 252)]}

    def test_original_slot_retained_and_optimizer_rechecks_each_changed_quantity(self):
        view = several()
        terms = _terms(view, None, 100000)
        cash = Decimal(100000)

        def propose(rows, mode, callback, held=()):
            return allocate(view, rows, held, terms, cash, cash, cash, cash,
                            allocation=mode, quantity_check=callback)

        calls = []

        def check(day, ticker, quantity, close):
            calls.append((day, ticker, quantity, close))
            return ticker != "XNAS:A"

        for mode in ("rank", "skip", "optimize"):
            a, b = propose([stock(), stock("B", 2)], mode, check)
            self.assertEqual((a["reason"], a["proposed_quantity"]), ("quantity_veto", 99))
            self.assertEqual(b["quantity"], 0 if mode == "rank" else 99)
        self.assertEqual(calls[0], (view.as_of, "XNAS:A", 99, 100))
        calls.clear()
        propose([stock("C"), stock("D", 2)], "optimize", check, [holding(exposure=6000)])
        self.assertEqual({qty for _, name, qty, _ in calls if name == "XNAS:C"}, {99, 40})
        calls.clear()
        propose([stock(expected_gross=0), stock("C", 2, volume=1)], "rank", check)
        self.assertFalse(calls)
        for bad in (1, None, "ok"):
            with self.assertRaises(ValueError):
                propose([stock()], "rank", lambda *_, value=bad: value)

    def test_probability_tie_unavailable_and_first_exact_representable_survivor(self):
        for value, expected in [(Fraction(1, 2), "quantity_veto"), (None, "quantity_unavailable"),
                                (Fraction(1, 2) + Fraction(1, 10**90), None)]:
            pools = Pool(doubled=value)
            result = compare(self.view, self.rows, pools, detail=1)
            self.assertTrue(result["quantity_model"] and result["recover_sales"])
            json.dumps(result, allow_nan=False)
            for case in result["scenarios"]:
                book = case["quantity"]
                self.assertEqual(book["reasons"], {expected: 1} if expected else {})
                self.assertEqual(book["reserved"], int(expected is None))
                audit = case["quantity_audit"]
                for method in ("refit", "quantity"):
                    summary = audit[method]["all"]
                    self.assertEqual(summary["stressed_vetoed"], int(expected == "quantity_veto"))
                    self.assertEqual(summary["stressed_unsupported"], int(value is None))
                last, = audit["quantity"]["last_proposals"]
                self.assertEqual(last["stressed"]["cost_multiple"], 2)
                self.assertEqual(last["reason"], expected)
                self.assertEqual(case["quantity_last_common_close"]["date"], case["due"])
                if value is None:
                    self.assertIsNone(case["quantity_vs_refit"])
                elif expected:
                    self.assertIsNone(case["quantity_vs_refit"]["checks"]["positive_net"])
                else:
                    self.assertEqual(case["quantity_vs_refit"]["net_change"], 0)
                    self.assertTrue(case["quantity_vs_refit"]["checks"]["at_least_control_net"])
                    self.assertFalse(case["quantity_vs_refit"]["checks"]["higher_net"])

    def test_controls_and_brier_are_matched_to_cost_case_and_signal_year(self):
        first = next(i for i, d in enumerate(self.view.sessions) if d.year == 2026)
        # A competing offer in January shares the first account's occupied slot.
        rows = {i: [row(self.view, i)] for i in (first - 1, first)}
        control = compare(self.view, rows, None, detail=10)
        self.assertNotIn("quantity_model", control)
        pools = Pool()
        report = compare(self.view, rows, pools, detail=10)
        self.assertEqual(report["comparison_id"], compare(self.view, rows, Pool())["comparison_id"])
        for old, case, expected in zip(control["scenarios"], report["scenarios"], (1/16, 1/9), strict=True):
            self.assertEqual({k: case[k] for k in old}, old)
            self.assertEqual(case["quantity"]["reasons"], {"duplicate_ticker": 1})
            self.assertEqual(case["quantity"]["sales"], case["refit"]["sales"])
            for name in ("refit", "quantity"):
                audit = case["quantity_audit"][name]
                self.assertEqual(audit["by_signal_year"]["2025"], audit["warmup"])
                self.assertEqual(audit["main"]["issued"], 0)
                self.assertIsNone(audit["main"]["lower_brier"])
                all_sales = audit["all"]
                self.assertEqual((all_sales["issued"], all_sales["completed"], all_sales["scored"]), (1, 1, 1))
                self.assertEqual(all_sales["wins"], 1)
                self.assertAlmostEqual(all_sales["brier"]["quantity"], expected)
                self.assertAlmostEqual(all_sales["brier"]["refit"], .16)
                self.assertAlmostEqual(all_sales["brier"]["prior"], .25)
                self.assertTrue(all_sales["lower_brier"] and all_sales["no_higher_brier"])
        self.assertEqual({item[1] for item in pools.seen}, {self.view.sessions[first-1]})

    def test_unsupported_refit_scores_exclude_comparisons_and_malformed_forecasts_fail(self):
        case = compare(self.view, self.rows, Pool(normal=None))["scenarios"][0]
        sample = case["quantity_audit"]["refit"]["all"]
        self.assertEqual((sample["issued"], sample["completed"], sample["unsupported"]), (1, 1, 1))
        self.assertTrue(all(v is None for v in sample["brier"].values()))
        self.assertIsNone(sample["lower_brier"])
        for bad in (1, True, .6, Fraction(-1, 2), Fraction(81, 100)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compare(self.view, self.rows, Pool(doubled=bad))
        for inputs in (None, {}, {"prior": .5, "profit": Decimal(".6"), "sale_rise": Decimal(".8")}):
            with self.assertRaises(ValueError):
                compare(self.view, {252: [row(self.view, 252, quantity_inputs=inputs)]}, Pool())

    def test_refit_hurdle_and_initial_gates_precede_estimating_even_unfilled_names(self):
        pools = Pool()
        for extra, why in (({"original": "below_half"}, "original_rejection"),
                           ({"refit": "below_prior"}, "refit_veto"), ({"expected_gross": 0}, "cost_hurdle")):
            case = compare(self.view, {252: [row(self.view, 252, **extra)]}, pools)["scenarios"][0]
            self.assertEqual(case["quantity"]["reasons"], {why: 1})
        self.assertFalse(pools.seen)
        self.data["bars"][2*253].update(open=130, high=131)
        result = compare(market(self.data), self.rows, pools)
        for case in result["scenarios"]:
            sample = case["quantity_audit"]["quantity"]["all"]
            self.assertEqual((sample["issued"], sample["unfilled"], sample["completed"]), (1, 1, 0))
            self.assertIsNone(sample["lower_brier"])
        self.assertEqual({item[2] for item in pools.seen}, {self.rows[252][0]["close"]})

    def test_opening_split_cannot_revise_the_closing_forecast(self):
        self.data["actions"] = [{"kind": "split", "ticker": "XNAS:007.A", "issuer": "CITY",
                                 "numerator": 2, "denominator": 1, "ex_date": self.data["sessions"][253]["date"],
                                 "known_at": self.data["sessions"][252]["decision"]}]
        for bar in self.data["bars"][506::2]:
            for key in ("open", "high", "low", "close"):
                bar[key] /= 2
        result = compare(market(self.data), self.rows, Pool(), detail=10)
        for case in result["scenarios"]:
            reserve, buy, _ = case["quantity"]["last_events"]
            forecast, = case["quantity_audit"]["quantity"]["last_proposals"]
            self.assertEqual(forecast["quantity"], reserve["quantity"])
            self.assertEqual(2*forecast["quantity"], buy["quantity"])

    def test_fixed_repricing_separates_slippage_rounded_session_invoices_and_order_change(self):
        self.data.update(cost_bps=0, charges={"version": 2, "buy": [], "sell": [], "session": [
            {"name": "venue", "fixed": 2, "increment": 1}]})
        self.data["bars"][506]["high"] = 140  # purchase and target on one date
        normal, doubled = compare(market(self.data), self.rows, Pool(), detail=5)["scenarios"]
        for name in ("refit", "quantity"):
            reserve, _, sale = normal[name]["last_events"]
            self.assertEqual(sale["charges"], 2)
            bridge = normal["fixed_fill_stress"][name]
            self.assertEqual(bridge["fee_effect"], -2)
            slip_loss = reserve["quantity"] * (self.data["bars"][506]["open"] + self.rows[252][0]["target"]) * .0005
            self.assertAlmostEqual(bridge["slippage_effect"], -slip_loss)
            self.assertAlmostEqual(bridge["fixed_net"], sale["net_pnl"] - slip_loss - 2)
            self.assertAlmostEqual(bridge["doubled_net"], doubled[name]["sales"]["net_pnl"])
            self.assertAlmostEqual(bridge["fixed_net"] + bridge["remaining_effect"], bridge["doubled_net"])

    def test_stress_can_change_size_and_reassign_the_slot_to_another_signal(self):
        self.data["cost_bps"] = 80
        view = market(self.data)

        class Sized(Pool):
            def estimate(self, name, day, close, quantity, terms, rise):
                vote = Fraction(1, 2) if day == view.sessions[252] and quantity == 78 else Fraction(2, 3)
                self.votes[2] = vote
                return super().estimate(name, day, close, quantity, terms, rise)

        normal, doubled = compare(view, {i: [row(view, i)] for i in (252, 253)}, Sized())["scenarios"]
        self.assertEqual(normal["quantity"]["reasons"], {"duplicate_ticker": 1})
        self.assertEqual(doubled["quantity"]["reasons"], {"quantity_veto": 1})
        self.assertEqual(doubled["quantity_audit"]["refit"]["all"]["stressed_vetoed"], 1)
        self.assertEqual(doubled["quantity_audit"]["quantity"]["all"]["stressed_gate"]["above_prior"], 1)
        control = normal["fixed_fill_stress"]["refit"]
        self.assertEqual((control["shared"], control["shared_changes"]["quantity"]), (1, 1))
        self.assertAlmostEqual(control["remaining_effect"], control["contributions"]["shared"])
        # The same raw prices and quantities at ten basis points of slip per side.
        buy = Decimal(str(self.data["bars"][2*253]["open"])) * 79 * Decimal("1.001")
        sell = Decimal(str(self.data["bars"][2*267]["close"])) * 79 * Decimal(".999")
        self.assertAlmostEqual(control["fixed_net"], float(sell * Decimal(".992") - buy * Decimal("1.008")))
        moved = normal["fixed_fill_stress"]["quantity"]
        self.assertEqual((moved["shared"], moved["removed"], moved["added"]), (0, 1, 1))
        self.assertEqual(moved["contributions"]["removed"], -moved["fixed_net"])
        self.assertEqual(moved["contributions"]["added"], doubled["quantity"]["sales"]["net_pnl"])

    def test_no_unresolved_or_pending_price_supplies_a_score_or_bridge(self):
        for cutoff, status in ((252, "pending"), (253, "open")):
            case = compare(market(self.data, cutoff), self.rows, Pool())["scenarios"][0]
            self.assertEqual(case["quantity_audit"]["quantity"]["all"][status], 1)
            self.assertIsNone(case["quantity_vs_refit"])
            self.assertIsNone(case["fixed_fill_stress"]["refit"])
        self.data["bars"][2*254]["received_at"] = self.data["sessions"][255]["open"]
        case = compare(market(self.data), self.rows, Pool())["scenarios"][0]
        self.assertEqual(case["quantity_audit"]["refit"]["all"]["unresolved"], 1)
        self.assertIsNone(case["quantity_vs_refit"])
        self.assertIsNone(case["fixed_fill_stress"]["quantity"])

    def test_grid_has_independent_rank_stop_review_and_costs_per_cohort(self):
        data = fixture(count=345)
        view = market(data)
        rows = {i: [row(view, i)] for i in (252, 253)}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            header = {k: data[k] for k in ("exchange", "source_id", "calendar_id")}
            path.write_text(json.dumps(dict(header, format=1, notices=[])))
            options = FundingOptions(grid=True, split_on=view.sessions[253], notices=path)
            report = compare(view, rows, Pool(), options=options, periods={"swing": 15, "positional": 90})
        self.assertEqual(len(report["scenarios"]), 96)
        for case in report["scenarios"]:
            self.assertEqual(case["quantity"]["sales"], case["refit"]["sales"])
            self.assertEqual(case["quantity_vs_refit"]["net_change"], 0)
            self.assertEqual("fixed_fill_stress" in case, case["costs"] == "normal")
