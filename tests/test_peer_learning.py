"""Synthetic chronological checks on matched market and peer corrections."""

import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.peer_learning import PeerWalk

FORECAST = {
    "profit_probability": .4, "profit_probability_exact": "0.4", "profit_prior": .45,
    "sale_rise_probability": .6, "sale_rise_probability_exact": "0.6",
    "expected_gross": -.01, "judgment": "below_prior",
}
START = date(2023, 1, 1)
NEXT = date(2024, 1, 1)
WIN = {"status": "completed", "reason": "time", "sale_rise": True, "win": True}
LOSS = {"status": "completed", "reason": "time", "sale_rise": False, "win": False}
SALE = {"coverage": {"complete": True}, "normal": WIN, "doubled": LOSS}


def features(market=1, peer=1):
    return {"market_feature": market, "peer_feature": peer}


def cohort(walk, day, n, context, result=SALE):
    walk.begin(day)
    for _ in range(n):
        decision = walk.project(FORECAST, context)
        walk.record(decision, day + timedelta(days=15), result)
    return decision


class PeerTests(unittest.TestCase):
    def test_reject_changed_offer_or_outside_sale_before_consuming_decision(self):
        end = START + timedelta(days=15)
        original = dict(WIN, ticker="XNAS:AAA", issuer="ALPHA", signal_date=str(START), rank=1, day=str(end))
        for changed in ({"day": str(end + timedelta(days=1))}, {"day": str(START)},
                        {"signal_date": str(START - timedelta(days=1))}, {"rank": 2},
                        {"ticker": "XNAS:BBB"}, {"issuer": "BETA"}):
            for cost in ("normal", "doubled"):
                with self.subTest(cost=cost, changed=changed):
                    w = PeerWalk()
                    w.begin(START)
                    d = w.project(FORECAST, features())
                    pair = dict(SALE, normal=original, doubled=original)
                    pair[cost] = {**original, **changed}
                    with self.assertRaises(ValueError):
                        w.record(d, end, pair)
                    # The refusal cannot bind the clock or release a training row.
                    w.record(d, end + timedelta(days=1), {"coverage": {"complete": True}, "normal": original})
                    w.begin(end + timedelta(days=1))
                    self.assertEqual(w.report()["market"]["training_sales"], 0)
                    w.begin(end + timedelta(days=2))
                    self.assertEqual(w.report()["market"]["training_sales"], 1)

    def test_damaged_receipt_cannot_claim_an_abstained_or_excluded_decision(self):
        end = START + timedelta(days=15)
        for forecast, context, complete in ((FORECAST, features(market=None), True),
                                            ({"judgment": "abstained"}, features(), True),
                                            (FORECAST, features(), False)):
            for cost, damaged in (("normal", dict(WIN, reason="mark")),
                                  ("doubled", {"status": "skipped", "reason": "target"})):
                with self.subTest(context=context, complete=complete, cost=cost):
                    w = PeerWalk()
                    w.begin(START)
                    d = w.project(forecast, context)
                    view = {"coverage": {"complete": complete}}
                    with self.assertRaises(ValueError):
                        w.record(d, end, {**view, cost: damaged})
                    w.record(d, end, view)
                    w.begin(end + timedelta(days=1))
                    self.assertEqual(w.report()["market"]["training_sales"], 0)

    def test_an_inconsistent_interruption_cannot_supply_a_training_row(self):
        end = START + timedelta(days=15)
        w = PeerWalk()
        w.begin(START)
        d = w.project(FORECAST, features())
        for change in ({"first_gap": str(end)}, {"reason": "missing_session"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                w.record(d, end, dict(SALE, coverage={"complete": True, **change}))
        w.record(d, end, dict(SALE, normal={"status": "skipped", "reason": "invalid_stop", "day": str(START)}))
        w.begin(end + timedelta(days=1))
        self.assertEqual(w.report()["market"]["training_sales"], 0)

    def test_strict_terminal_clock_filters_only_original_completed_labels(self):
        walk = PeerWalk()
        walk.begin(START)
        for forecast, context, result in (
            (FORECAST, features(), SALE),
            (FORECAST, features(peer=None), SALE),
            (FORECAST, features(market=None), SALE),
            (FORECAST, features(), dict(SALE, coverage={"complete": False})),
            (FORECAST, features(), dict(SALE, normal={"status": "unfilled"}, doubled=WIN)),
            (FORECAST, features(), dict(SALE, normal={"status": "unresolved"})),
            (FORECAST, features(), dict(SALE, normal={"status": "skipped"})),
            ({"judgment": "abstained"}, features(), SALE),
        ):
            d = walk.project(forecast, context)
            walk.record(d, START + timedelta(days=15), result)
        self.assertIsNone(d.models)
        self.assertIsNone(d.report()["models"])
        cohort(walk, START + timedelta(days=1), 3, features(peer=None))
        walk.begin(START + timedelta(days=15))
        self.assertEqual(walk.report()["market"]["training_sales"], 0)
        walk.begin(START + timedelta(days=16))
        before = walk.project(FORECAST, features())
        self.assertEqual(before.report()["market"]["training_sales"], 2)
        self.assertEqual(before.report()["peers"]["training_sales"], 1)
        walk.begin(START + timedelta(days=17))
        report = walk.report()
        self.assertEqual(report["market"]["training_sales"], 5)
        self.assertEqual(report["market"]["training_dates"], 2)
        self.assertEqual(report["market"]["training_through"], "2023-01-17")
        self.assertEqual(report["peers"]["training_through"], "2023-01-16")
        self.assertEqual(before.report()["market"]["training_sales"], 2)
        self.assertFalse(report["automatic_promotion"])
        json.dumps([before.report(), report], allow_nan=False)

    def test_equal_date_weights_separate_outcomes_no_intercept_no_gross_correction(self):
        walk = PeerWalk()
        # Each of the two groups has 60 dates, with four times as many
        # observations on a profitable date as on a losing date.
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            for i in range(120):
                if i % 2:
                    cohort(walk, START + timedelta(days=i), 1, features(peer=-1), dict(SALE, normal=LOSS))
                else:
                    cohort(walk, START + timedelta(days=i), 4, features())
            walk.begin(date(2023, 12, 31))
            warm = walk.project(FORECAST, features())
            self.assertEqual(warm.report()["market"]["status"], "warmup_year")
            self.assertEqual(warm.models["peers"], warm.models["original"])
            walk.begin(NEXT)
            decision = walk.project(FORECAST, features())
            flat = walk.project(FORECAST, features(0, 0))
        self.assertEqual(set(decision.models), {"original", "market", "peers"})
        for name in ("market", "peers"):
            self.assertEqual(decision.report()[name]["status"], "adjusted")
            self.assertEqual(decision.report()[name]["training_sales"], 300)
            self.assertEqual(decision.models[name]["gross"], Decimal("-.01"))
            self.assertEqual(flat.models[name], flat.models["original"])
        # X'X is diagonal with 120 for both regressors, plus 25 penalty.
        market, peers = decision.models["market"], decision.models["peers"]
        self.assertAlmostEqual(float(market["sale_rise"]), .6 - 12 / 145)
        self.assertAlmostEqual(float(market["profit"]), .4 + 12 / 145)
        self.assertAlmostEqual(float(peers["sale_rise"]), .6 + 48 / 145)
        self.assertAlmostEqual(float(peers["profit"]), .4 + 72 / 145)
        self.assertEqual(peers["judgment"], "kept")

    def test_collinear_features_use_joint_ridge_and_training_stays_uncorrected(self):
        walk = PeerWalk()
        x = features(1, 2)
        for i in range(120):
            cohort(walk, START + timedelta(days=i), 3, x)
        first = cohort(walk, NEXT, 3, x)
        self.assertEqual(first.models["peers"]["sale_rise"], Decimal(".984"))
        self.assertEqual(first.models["peers"]["profit"], Decimal(".976"))
        # Today's labels and any edits to outward display dictionaries must
        # not change today's scores or the next batch's original residuals.
        another = walk.project(FORECAST, x)
        self.assertEqual(first.models, another.models)
        another.models["original"]["profit"] = Decimal(".99")
        walk.record(another, NEXT + timedelta(days=15), SALE)
        walk.begin(NEXT + timedelta(days=16))
        later = walk.project(FORECAST, x)
        self.assertAlmostEqual(float(later.models["peers"]["profit"]), .4 + .6 * 605 / 630)
        self.assertAlmostEqual(float(later.models["market"]["profit"]), .4 + .6 * 121 / 146)

    def test_independent_history_gates_and_correct_fallbacks(self):
        walk = PeerWalk()
        walk.begin(START)  # a missed first planned date starts the warmup
        for i in range(119):
            cohort(walk, NEXT + timedelta(days=i), 3, features())
        walk.begin(NEXT + timedelta(days=134))
        short = walk.project(FORECAST, features())
        self.assertEqual(short.report()["market"]["training_sales"], 357)
        self.assertEqual(short.report()["market"]["status"], "insufficient_history")
        self.assertEqual(short.models["original"], short.models["peers"])
        cohort(walk, NEXT + timedelta(days=135), 3, features(peer=None))
        walk.begin(NEXT + timedelta(days=151))
        partial = walk.project(FORECAST, features())
        self.assertEqual(partial.report()["market"]["status"], "adjusted")
        self.assertEqual(partial.report()["peers"]["status"], "insufficient_history")
        self.assertEqual(partial.report()["peers"]["source"], "market")
        self.assertNotEqual(partial.models["market"], partial.models["original"])
        self.assertEqual(partial.models["peers"], partial.models["market"])
        walk.record(partial, NEXT + timedelta(days=166), SALE)
        walk.begin(NEXT + timedelta(days=167))
        for context, source, reason in ((features(None), "original", "missing_market"),
                                        (features(peer=None), "market", "missing_peer")):
            missing = walk.project(FORECAST, context)
            self.assertEqual(missing.models["peers"], missing.models[source])
            self.assertEqual(missing.report()["peers"]["source"], source)
            self.assertEqual(missing.report()["peers"]["status"], reason)
        self.assertEqual(walk.project(FORECAST, features()).report()["peers"]["status"], "adjusted")
        report = walk.report()
        self.assertEqual(report["warmup_year"], 2023)
        self.assertEqual(report["peers"]["adjustment_counts"]["adjusted"], 1)
        self.assertEqual(sum(report["peers"]["adjustment_counts"].values()), report["projected"])

    def test_only_usable_sales_count_in_each_date_denominator_and_sales_gate(self):
        walk = PeerWalk()
        for i in range(120):
            day = START + timedelta(days=i)
            cohort(walk, day, 2, features())
            missing = walk.project(FORECAST, features(peer=None))
            walk.record(missing, day + timedelta(days=15), dict(SALE, normal=LOSS))
        d = cohort(walk, NEXT, 60, features())
        self.assertEqual(d.report()["peers"]["training_sales"], 240)
        self.assertEqual(d.report()["peers"]["status"], "insufficient_history")
        self.assertAlmostEqual(float(d.models["market"]["profit"]), .4 + 120 * (.6 - 1 / 3) / 145)
        walk.begin(NEXT + timedelta(days=16))
        forecast = walk.project(FORECAST, features())
        self.assertEqual(forecast.report()["peers"]["training_sales"], 300)
        self.assertAlmostEqual(float(forecast.models["peers"]["profit"]), .4 + .6 * 242 / 267)

    def test_clipping_exact_judgments_and_invalid_inputs(self):
        walk = PeerWalk()
        with self.assertRaises(ValueError):
            walk.project(FORECAST, features())
        walk.begin(START)
        for invalid in (datetime(2024, 1, 1), START):
            with self.assertRaises(ValueError):
                walk.begin(invalid)
        for value in (True, "3", float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                walk.project(FORECAST, features(peer=value))
        with self.assertRaises(ValueError):
            walk.project(dict(FORECAST, judgment="kept"), features())
        exact = dict(FORECAST, judgment="kept", profit_probability=.45,
                     profit_probability_exact="0.4500000000000000001")
        d = walk.project(exact, features(-100, 100))
        self.assertEqual((d.report()["market_feature"], d.report()["peer_feature"]), (-3, 3))
        self.assertEqual(d.models["market"]["judgment"], "kept")
        with self.assertRaises(ValueError):
            walk.record(d, START, SALE)
        with self.assertRaises(ValueError):
            walk.record(d, NEXT, dict(SALE, normal=dict(WIN, win=1)))
        walk.record(d, NEXT, SALE)
        with self.assertRaises(ValueError):
            walk.record(d, NEXT, SALE)
        other = walk.project(FORECAST, features())
        with self.assertRaises(ValueError):
            walk.record(other, NEXT + timedelta(days=1), SALE)
        walk.begin(START + timedelta(days=1))
        with self.assertRaises(ValueError):
            walk.record(other, NEXT, SALE)
        with self.assertRaises(ValueError):
            walk.record(walk.project(FORECAST, features()), NEXT, SALE)
