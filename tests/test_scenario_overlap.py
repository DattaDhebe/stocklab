"""A repeated funded experiment cannot turn one issuer decision into many independent trials."""

import json
import unittest
from decimal import Decimal
from itertools import product

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import _Pair
from stock_pick_lab.scenario_overlap import overlap
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_spacing_funding import vote


def grid(view, batches, *, notices=False, indexes=None, detail=0, through=268):
    days = view.sessions
    indexes = indexes or tuple(batches)
    reviews = ("first_close", "second_close") if notices else ("none",)
    pairs = []
    for costs, stop, review in product(("normal", "doubled"), ("standard", "adverse"), reviews):
        notice = {}
        if review == "second_close":
            row = batches[252][0]
            notice[(row["ticker"], row["issuer"])] = {days[252]}
        terms = _terms(view, None, 100000, 1 if costs == "normal" else 2)
        methods = ("original", "confirmed", "refit", "delayed", "spaced")
        pair = _Pair(days, "all", indexes, "swing", 15, costs, terms, Decimal(100000),
                     ("rank", stop, review), notice, detail, methods, None, 2025, dependence=True)
        pairs.append(pair)
    for i in range(indexes[0], min(through, pairs[0].end) + 1):
        close = view.at(i).market(selector="full")
        for pair in pairs:
            pair.step(i, close, batches, days[i + 1:i + 16], set(), {})
    return pairs


class ScenarioOverlapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market = market(fixture(count=269))
        cls.a, cls.b = (vote(cls.market, i, refit=True, spaced=True) for i in (252, 253))

    def test_observations_are_matched_by_issuer_and_signal_not_account_or_exit(self):
        batches = {252: [self.a], 253: [self.b]}
        pairs = grid(self.market, batches, notices=True)
        result = overlap(pairs)
        self.assertEqual(result, overlap(list(reversed(grid(self.market, batches, notices=True, detail=2)))))
        self.assertTrue(result["complete"])
        self.assertFalse(result["independent_validation"])
        self.assertEqual(result["scenarios"], 8)
        self.assertEqual(result["offers"]["appearances"], 16)
        self.assertEqual(result["confirmed"]["appearances"], 12)
        self.assertEqual(result["confirmed"]["multiplicity"], {"4": 1, "8": 1})
        for stage in ("proposed", "reserved", "attempts", "filled", "completed"):
            sample = result[stage]
            self.assertEqual(sample["appearances"], 8)
            self.assertEqual(sample["distinct_signal_issuer"], 2)
            self.assertEqual(sample["distinct_signal_dates"], 2)
            self.assertEqual(sample["distinct_issuers"], 1)
            self.assertEqual(sample["distinct_sets"], 2)
            self.assertEqual(sample["multiplicity"], {"4": 2})
            self.assertEqual(sample["repeated_pairs"], 2)
            self.assertEqual(sample["repeat_appearances"], 6)
            self.assertEqual(sample["first_signal"], str(self.market.sessions[252]))
            self.assertEqual(sample["last_signal"], str(self.market.sessions[253]))
        self.assertEqual(result["opportunity_ceiling"], 2)
        self.assertEqual(result["due"], result["through"])
        for account in result["accounts"]:
            self.assertEqual(account["completed"], 1)
            self.assertEqual(account["first_sale"], account["last_sale"])
            self.assertNotIn("details", account)
        json.dumps(result, allow_nan=False)

    def test_aliases_count_as_one_per_setting_and_same_issuer_on_another_date_counts_again(self):
        alias = dict(self.a, rank=2, ticker="XNAS:CLASS.B")
        result = overlap(grid(self.market, {252: [self.a, alias], 253: [self.b]}))
        self.assertEqual(result["offers"]["records"], 12)
        self.assertEqual(result["offers"]["aliases"], 4)
        self.assertEqual(result["offers"]["appearances"], 8)
        self.assertEqual(result["offers"]["multiplicity"], {"4": 2})
        self.assertEqual(result["completed"]["multiplicity"], {"4": 1})

    def test_rejections_and_positive_proposals_stopped_by_costs_are_distinct_from_reservations(self):
        vetoed = vote(self.market, 253, refit=True, spaced=False)
        result = overlap(grid(self.market, {252: [dict(self.a, expected_gross=0.)], 253: [vetoed]}))
        self.assertEqual([result[k]["appearances"] for k in ("offers", "confirmed", "proposed", "reserved")],
                         [8, 4, 4, 0])
        self.assertEqual(result["attempts"]["distinct_sets"], 1)
        self.assertIsNone(result["attempts"]["first_signal"])
        self.assertEqual(result["opportunity_ceiling"], 0)

    def test_refused_opening_is_attempted_and_never_completed(self):
        data = fixture(count=269)
        data["bars"][2 * 253]["volume"] = 1
        result = overlap(grid(market(data), {252: [self.a]}))
        self.assertTrue(result["complete"])
        self.assertEqual(result["attempts"]["appearances"], 4)
        self.assertEqual(result["filled"]["appearances"], 0)
        self.assertEqual(result["completed"]["multiplicity"], {})
        self.assertTrue(all(row["unfilled"] == 1 for row in result["accounts"]))

    def test_pending_orders_open_lots_and_missing_reservations_are_not_final_evidence(self):
        rows = {252: [self.a]}
        for at, attempts, pending, holdings in [(252, 0, 1, 0), (253, 4, 0, 1)]:
            result = overlap(grid(self.market, rows, through=at))
            self.assertFalse(result["complete"])
            self.assertIsNone(result["opportunity_ceiling"])
            self.assertEqual(result["attempts"]["appearances"], attempts)
            self.assertEqual(result["completed"]["appearances"], 0)
            self.assertTrue(all(row["pending_orders"] == pending and row["open_positions"] == holdings
                                for row in result["accounts"]))
        halted = overlap(grid(self.market, {253: [self.b]}, indexes=(252, 253)))
        self.assertFalse(halted["complete"])
        self.assertIsNone(halted["opportunity_ceiling"])
        self.assertEqual(halted["offers"]["appearances"], 0)
        self.assertTrue(all(row["unreached"] == 1 and row["halt"]["reason"] == "missing_reservation"
                            for row in halted["accounts"]))

    def test_not_started_is_distinct_from_idle_and_a_late_halt_preserves_only_the_prefix(self):
        future = overlap(grid(self.market, {252: []}, through=251))
        self.assertFalse(future["complete"])
        self.assertIsNone(future["through"])
        self.assertIsNone(future["opportunity_ceiling"])
        idle = overlap(grid(self.market, {252: []}))
        self.assertTrue(idle["complete"])
        self.assertEqual(idle["opportunity_ceiling"], 0)
        self.assertEqual(idle["offers"]["distinct_sets"], 1)
        late = overlap(grid(self.market, {252: [self.a]}, indexes=(252, 268)))
        self.assertFalse(late["complete"])
        self.assertIsNone(late["due"])
        self.assertIsNone(late["opportunity_ceiling"])
        self.assertEqual(late["completed"]["multiplicity"], {"4": 1})
        self.assertTrue(all(row["last_sale"] < row["halt"]["date"] for row in late["accounts"]))

    def test_changed_notice_or_issuer_cannot_invent_a_round_trip(self):
        pairs = grid(self.market, {252: [self.a]}, notices=True)
        for pair in pairs:
            book = pair.books["spaced"]
            book.notices = {}
        with self.assertRaises(ValueError):
            overlap(pairs)
        pairs = grid(self.market, {252: [self.a]})
        key, = pairs[0].forecasts
        for pair in pairs:
            pair.forecasts[key] = dict(self.a, issuer="INVENTED")
        with self.assertRaises(ValueError):
            overlap(pairs)

    def test_only_one_complete_rank_product_can_be_compared(self):
        pairs = grid(self.market, {252: [self.a]}, through=252)
        for invalid in ([], pairs[:2], [*pairs, pairs[0]], pairs[:-1] + pairs[:1]):
            with self.assertRaises(ValueError):
                overlap(invalid)
        for key, value in (("allocation", "equal"), ("cohort", "earlier"),
                           ("first_signal", "2020-01-01"), ("review", "first_close")):
            previous = pairs[0].settings[key]
            pairs[0].settings[key] = value
            with self.assertRaises(ValueError):
                overlap(pairs)
            pairs[0].settings[key] = previous
        pairs[0].through = self.market.sessions[253]
        with self.assertRaises(ValueError):
            overlap(pairs)

    def test_forecast_trail_sales_and_order_totals_must_reconcile(self):
        pairs = grid(self.market, {252: [self.a]})
        book = pairs[0].books["spaced"]
        key, = book.trail
        event = book.trail[key]
        book.trail[key] = (*event[:2], 2)
        with self.assertRaises(ValueError):
            overlap(pairs)
        book.trail[key] = event
        pairs[0].forecasts[key] = dict(self.a, issuer="REPLACED")
        with self.assertRaises(ValueError):
            overlap(pairs)
        pairs[0].forecasts[key] = self.a
        book._orders.sized += 1
        with self.assertRaises(ValueError):
            overlap(pairs)
        book._orders.sized -= 1
        book.sales[0]["day"] = str(self.market.sessions[268])
        with self.assertRaises(ValueError):
            overlap(pairs)
