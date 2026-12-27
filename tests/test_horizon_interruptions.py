"""Synthetic outcomes from the verified portion of a broken observation window."""

import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from fractions import Fraction

from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence
from stock_pick_lab.horizon_coverage import coverage
from stock_pick_lab.horizon_interruptions import interrupt
from stock_pick_lab.horizon_sale import replay_sale
from tests.test_horizon_sale import LEVELS, action, bar, history, inputs


def observation(data, *, gap=None, levels=LEVELS):
    data = deepcopy(data)
    if gap is not None:
        del data["bars"][2 * (199 + gap)]
    view, row, signal, period, model, capital, levels = inputs(data, levels=levels)
    terms = {"normal": model, "doubled": _terms(view, None, capital, 2)}
    original = {
        "coverage": coverage(view, row, signal, period),
        "benchmark": {cost: model.benchmark_return(view, period) for cost, model in terms.items()},
        **{cost: replay_sale(view, row, signal, period, model, capital, levels)
           for cost, model in terms.items()},
    }
    return view, row, signal, period, terms, capital, levels, original


class HorizonInterruptionTests(unittest.TestCase):
    def assert_unresolved(self, result):
        self.assertEqual(result["status"], "unresolved")
        self.assertNotIn("sale_labels", result)
        for key in ("net_return", "gross_return", "sale_rise", "win", "label_available_at"):
            self.assertIsNone(result[key])

    def test_early_sales_retain_both_cost_cases_and_original_label_clock(self):
        for n in (15, 90):
            for reason, move in (("stop", {"low": 96}), ("target", {"high": 108})):
                with self.subTest(n=n, reason=reason):
                    data = history(n)
                    bar(data, 2, **move)
                    args = observation(data, gap=n)
                    control = deepcopy(args[-1])
                    result = interrupt(*args)
                    self.assertEqual(control, args[-1])
                    self.assertEqual(result["first_gap"], data["sessions"][-1]["date"])
                    self.assertEqual(result["reason"], "missing_session")
                    for cost in ("normal", "doubled"):
                        sale = result[cost]
                        self.assertEqual(sale, control[cost])
                        self.assertEqual((sale["status"], sale["reason"]), ("completed", reason))
                        self.assertEqual(datetime.fromisoformat(sale["label_available_at"]),
                                         args[0].evidence.standard_decision)
                    self.assertLess(result["doubled"]["net_return"], result["normal"]["net_return"])

    def test_refusal_and_sale_can_differ_across_cost_cases(self):
        data = history()
        bar(data, 1, open=100.42, high=108)
        result = interrupt(*observation(data, gap=2))
        self.assertEqual(result["normal"]["status"], "completed")
        self.assertEqual(result["doubled"]["status"], "unfilled")
        self.assertEqual(result["doubled"]["reason"], "slipped_gap")
        self.assertNotIn("sale_labels", result["doubled"])

    def test_no_first_open_and_no_sale_before_gap_never_create_time_exits(self):
        for gap in (1, 2, 15):
            data = history()
            bar(data, 15, high=108)
            result = interrupt(*observation(data, gap=gap))
            for cost in ("normal", "doubled"):
                sale = result[cost]
                self.assert_unresolved(sale)
                self.assertEqual(sale["day"], result["first_gap"])
                self.assertEqual(sale["entry_day"] is None, gap == 1)
                self.assertEqual(sale["attempts"], [])
        skip = interrupt(*observation(data, gap=1, levels=(Fraction(89), Fraction(122))))
        self.assertEqual(skip["normal"]["status"], "skipped")

    def test_blocked_exit_cannot_retry_on_the_gap_or_take_a_later_print(self):
        data = history()
        bar(data, 1, high=108, volume=15000)
        bar(data, 2, open=109, high=110)
        del data["sessions"][201]["actions_reviewed_at"]
        result = interrupt(*observation(data))
        self.assertEqual(result["reason"], "actions_unknown")
        self.assertEqual(result["first_gap"], data["sessions"][201]["date"])
        self.assert_unresolved(result["normal"])
        attempt, = result["normal"]["attempts"]
        self.assertEqual(attempt["blocked_by"], "volume")
        self.assertEqual(result["normal"]["retry_days"], [])
        bar(data, 2, open=90, low=89, high=102)
        bar(data, 3, low=80)
        self.assertEqual(result, interrupt(*observation(data)))

    def test_calendar_action_and_price_conflicts_prevent_sale_on_same_session(self):
        for reason in ("calendar_unavailable", "action_timing", "missing_session"):
            data = history()
            bar(data, 3, high=108)
            day = data["sessions"][202]
            if reason == "calendar_unavailable":
                day.update(calendar_known_at=day["close"], calendar_expires_at=data["sessions"][203]["open"])
            elif reason == "action_timing":
                action(data, 3, kind="split", numerator=2, denominator=1)
                data["actions"][-1]["known_at"] = day["open"]
            else:
                data["bars"].append(dict(data["bars"][404], issuer="OTHER"))
            result = interrupt(*observation(data))
            self.assertEqual((result["first_gap"], result["reason"]), (day["date"], reason))
            self.assert_unresolved(result["normal"])
            self.assertEqual(result["normal"]["attempts"], [])

    def test_explicitly_disjoint_reassignment_preserves_only_original_interval(self):
        data = history()
        bar(data, 2, high=108)
        days = data["sessions"]
        listing = data["listings"][0]
        listing["through"] = days[203]["date"]
        later = dict(listing, issuer="OTHER", known_at=days[204]["open"], through=days[-1]["date"])
        later["from"] = days[204]["date"]
        data["listings"].append(later)
        for item in data["bars"][408::2]:
            item["issuer"] = "OTHER"
        args = observation(data)
        self.assertEqual(args[-1]["coverage"]["reason"], "ambiguous_listing")
        recovered = interrupt(*args)
        self.assertEqual(recovered["normal"]["reason"], "target")
        self.assertEqual(recovered["first_gap"], days[204]["date"])
        self.assertEqual(recovered["reason"], "listing_ineligible")
        earlier = interrupt(*observation(data, gap=2))
        self.assertEqual(earlier["first_gap"], days[201]["date"])
        self.assert_unresolved(earlier["normal"])
        later["from"] = days[203]["date"]
        overlap = interrupt(*observation(data))
        self.assertEqual(overlap["reason"], "ambiguous_listing")
        self.assert_unresolved(overlap["normal"])
        self.assertIsNone(overlap["normal"]["entry_day"])

    def test_incompatible_control_or_nonterminal_vintage_is_rejected(self):
        data = history()
        with self.assertRaises(ValueError):
            interrupt(*observation(data))
        args = observation(data, gap=7)
        view = args[0]
        late = Evidence(view.evidence._source, view.as_of, view.evidence.cutoff + timedelta(microseconds=1))
        with self.assertRaises(ValueError):
            interrupt(late.market(), *args[1:])
        args[-1]["coverage"]["first_gap"] = data["sessions"][-1]["date"]
        with self.assertRaises(ValueError):
            interrupt(*args)

    def test_revision_must_survive_terminal_vintage_and_precede_gap(self):
        data = history()
        bar(data, 2, high=108)
        sessions = data["sessions"]
        terminal = datetime.fromisoformat(sessions[-1]["decision"])
        revision = dict(data["bars"][402], high=101, low=95, revision=1,
                        received_at=(terminal + timedelta(microseconds=1)).isoformat())
        data["bars"].append(revision)
        self.assertEqual(interrupt(*observation(data, gap=5))["normal"]["reason"], "target")
        revision["received_at"] = sessions[-1]["decision"]
        args = observation(data, gap=5)
        self.assertEqual(args[-1]["normal"]["reason"], "stop")
        late = interrupt(*args)["normal"]
        self.assert_unresolved(late)
        self.assertEqual(late["reason"], "late_price_receipt")
        self.assertEqual(late["attempts"], [])
        revision["received_at"] = sessions[203]["decision"]
        self.assertEqual(interrupt(*observation(data, gap=5))["normal"]["reason"], "stop")
        revision.update(withdrawn=True, received_at=sessions[-1]["decision"])
        withdrawn = interrupt(*observation(data, gap=5))
        self.assertEqual(withdrawn["first_gap"], sessions[201]["date"])
        self.assert_unresolved(withdrawn["normal"])

    def test_late_action_review_and_dividend_receipt_cannot_supply_a_label(self):
        data = history()
        days = data["sessions"]
        action(data, 2, kind="dividend", amount=10, pay_date=days[206]["date"], settled_at=days[206]["close"])
        bar(data, 2, open=90, low=89, high=98, close=97)
        late = interrupt(*observation(data, gap=5))["normal"]
        self.assert_unresolved(late)
        self.assertEqual(late["reason"], "late_dividend_receipt")
        data["actions"][0].update(pay_date=days[203]["date"], settled_at=days[203]["close"])
        self.assertTrue(interrupt(*observation(data, gap=5))["normal"]["win"])
        days[201]["actions_reviewed_at"] = days[204]["open"]
        late = interrupt(*observation(data, gap=5))["normal"]
        self.assert_unresolved(late)
        self.assertEqual(late["reason"], "late_action_review")
        bar(data, 1, low=96)
        self.assertEqual(interrupt(*observation(data, gap=5))["normal"]["reason"], "stop")
