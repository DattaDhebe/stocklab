"""Synthetic annual cuts, date weights and exact order-specific cash tests."""

import json
import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.charges import ChargeSchedule
from stock_pick_lab.economics import _reservation_cost, _Terms, _terms
from stock_pick_lab.forecasts import prepare_forecasts
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizons import fictional_models
from stock_pick_lab.quantity_fits import (
    _Builder,
    _clearing_weight,
    _screen,
    _settle,
    build_pools,
)
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_horizon_sale import action, bar, history, inputs

PLAIN = _Terms(0, Decimal(1), 1, 0, 0)


def _ticket(price):
    schedule = ChargeSchedule.compile({"version": 1, "buy": [],
                                       "sell": [{"name": "ticket", "fixed": price, "increment": .01}]})
    return replace(PLAIN, charges=schedule, benchmark_gross=Decimal(1000))


def _cohort(days=120, *, rising=True, falling=True):
    builder = _Builder("swing")
    for i in range(days):
        signal = date(2021, 1, 1) + timedelta(days=i)
        # One rise on a two-sale date and one on a three-sale date.
        ratios = [Fraction(102 if i % 2 else 110, 100)] + [Fraction(99, 100)] * (1 + i % 2)
        rows = []
        for j, ratio in enumerate(ratios):
            if not rising:
                ratio = Fraction(1)
            elif not falling:
                ratio = Fraction(110, 100)
            sale = {"status": "completed", "reason": "time", "sale_rise": ratio > 1}
            rows.append(({"ticker": f"F{j}", "issuer": f"C{j}"}, sale, None, ratio))
        rows.append(({"ticker": "U", "issuer": "CU"}, {"status": "unfilled", "reason": "open_gap"}, None, None))
        builder.record(signal, signal + timedelta(days=15), rows, None)
    return builder


def _outcome(data, *, retry=False, **kwargs):
    view, row, day, period, terms, capital, levels = inputs(data, **kwargs)
    return _settle(view, row, levels, day, period, terms, capital, retry)


class QuantityFitsTests(unittest.TestCase):
    def test_other_valid_receipts_cannot_supply_a_training_sale_or_erase_one(self):
        # Each substituted result was honestly simulated on a different path.
        flat = history()
        target, stopped, refused = history(), history(), history()
        bar(target, 7, high=109)
        bar(stopped, 7, low=95)
        bar(refused, 1, open=101)
        for source, expected in ((target, "target"), (stopped, "stop"), (refused, "open_gap")):
            other = _outcome(source)[1]
            self.assertEqual(other["reason"], expected)
            with (self.subTest(reason=expected), patch("stock_pick_lab.quantity_fits._simulate", return_value=other),
                  self.assertRaises(ValueError)):
                _outcome(flat)

    def test_training_cannot_ignore_the_first_trigger_or_an_observation_gap(self):
        original = history()
        bar(original, 8, high=109)
        sale = _outcome(original)[1]
        self.assertEqual(sale["reason"], "target")
        earlier, interrupted = history(), history()
        for data in (earlier, interrupted):
            bar(data, 8, high=109)
        bar(earlier, 2, low=95)
        del interrupted["bars"][2 * 203]
        for data in (earlier, interrupted):
            with patch("stock_pick_lab.quantity_fits._simulate", return_value=sale), self.assertRaises(ValueError):
                _outcome(data)

    def test_annual_observation_belongs_to_one_offer_and_one_release(self):
        data = history()
        bar(data, 7, high=109)
        _, _, day, period, *_ = inputs(data)
        end = period[-1]
        original = _outcome(data)
        row, sale, gap, ratio = original
        for name, signal, due, batch in (
            ("swing", day, period[0], [original]),
            ("swing", day - timedelta(days=1), end, [original]),
            ("positional", day, end, [original]),
            ("swing", day, end, [(dict(row, issuer="OTHER"), sale, gap, ratio)]),
            ("swing", day, end, [(row, sale, "missing_session", ratio)]),
            ("swing", day, end, [(row, sale, gap, ratio + Fraction(1, 10**30))]),
            ("swing", day, end, [original, original]),
        ):
            pool = _Builder(name)
            with self.subTest(name=name, day=signal, end=due), self.assertRaises(ValueError):
                pool.record(signal, due, batch, None)
            self.assertEqual((pool.through, pool.states.total(), pool.dates), (None, 0, 0))
        pool = _Builder("swing")
        pool.record(day, end, [original], None)
        self.assertEqual((pool.through, pool.rises, pool.dates), (end, 1, 1))

    def test_configured_pool_cannot_replace_a_receipt_with_a_compact_label(self):
        signal = date(2025, 1, 1)
        day = signal + timedelta(days=15)
        compact = {"status": "completed", "reason": "time", "sale_rise": True}
        pool = _Builder("swing", ["XNAS"])
        with self.assertRaises(ValueError):
            pool.record(signal, day, [({"ticker": "XNAS:AA", "issuer": "AA"}, compact, None, Fraction(2))], None)
        self.assertEqual((pool.through, pool.states.total(), pool.dates), (None, 0, 0))

    def test_all_watch_names_stay_in_the_pool_beyond_the_first_three(self):
        data = fixture(count=253)
        original = data["bars"][::2]
        for i in range(3):
            ticker, issuer = f"XNAS:ALT{i}", f"ALTERNATE{i}"
            data["listings"].append(dict(data["listings"][0], ticker=ticker, issuer=issuer))
            data["bars"].extend(dict(bar, ticker=ticker, issuer=issuer) for bar in original)
        offers, gap = _screen(market(data), 252)
        self.assertIsNone(gap)
        self.assertEqual({item["issuer"] for item, _ in offers}, {r["issuer"] for r in data["listings"]})

    def test_exact_ratio_uses_actual_trigger_and_one_slippage_charge_per_leg(self):
        data = history()
        bar(data, 1, high=109)
        epsilon = Fraction(1, 7 * 10**18)
        levels = (Fraction(96) - epsilon, Fraction(108) + 2 * epsilon)
        _, sale, _, ratio = _outcome(data, levels=levels)
        self.assertEqual(sale["reason"], "target")
        self.assertEqual(ratio, levels[1] / 100)
        self.assertNotEqual(ratio, Fraction(str(sale["attempts"][-1]["raw"])) / 100)
        data = history(cost_bps=0)
        bar(data, 1, open=99.95)
        bar(data, 15, close=100.05)
        _, sale, _, ratio = _outcome(data)
        self.assertFalse(sale["sale_rise"])
        self.assertEqual(_clearing_weight((ratio,), (0, 1), 100, 99, PLAIN), 0)

    def test_split_quantity_and_paid_distributions_are_separate_from_a_price_rise(self):
        data = history()
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=50, high=51, low=49, close=50)
        pay = data["sessions"][202]
        action(data, 3, kind="dividend", amount=5, pay_date=pay["date"], settled_at=pay["close"])
        bar(data, 3, open=45, low=44, high=49, close=47)
        _, sale, _, ratio = _outcome(data)
        self.assertEqual((ratio, sale["win"], sale["sale_rise"]), (Fraction(98, 100), True, False))

    def test_missing_price_preserves_only_a_sale_available_before_the_gap(self):
        data = history()
        bar(data, 1, high=109)
        del data["bars"][2 * 203]
        row, sale, reason, ratio = _outcome(data)
        self.assertEqual((sale["status"], reason, ratio), ("completed", "missing_session", Fraction("1.08")))
        # Keep the second observation on its own signal and terminal dates.
        with patch("tests.test_evidence.date", return_value=date(2025, 1, 12)):
            later = history()
        bar(later, 1, high=109, received_at=later["sessions"][204]["open"])
        del later["bars"][2 * 203]
        late = _outcome(later)
        self.assertEqual((late[1]["status"], late[1]["reason"], late[3]), ("unresolved", "late_price_receipt", None))
        builder = _Builder("swing")
        day, period = inputs(data)[2:4]
        builder.record(day, period[-1], [(row, sale, reason, ratio)], None)
        day, period = inputs(later)[2:4]
        builder.record(day, period[-1], [late], {"reasons": ["history_gap"]})
        stats = json.loads(builder.freeze(day.year + 1).summary)
        self.assertEqual((stats["completed"], stats["gaps"], stats["recovered_sales"]), (1, 2, 1))
        self.assertEqual((stats["decision_gaps"], stats["states"]["unresolved"]), (1, 1))

    def test_retry_policy_keeps_the_original_refusal_and_uses_the_next_eligible_open(self):
        data = history()
        bar(data, 1, high=108, volume=15000, received_at=data["sessions"][201]["open"])
        bar(data, 2, open=104, high=105)
        bar(data, 3, open=93, low=92)
        self.assertEqual(_outcome(data)[3], Fraction("1.04"))
        _, sale, _, ratio = _outcome(data, retry=True)
        self.assertEqual((sale["reason"], ratio, sale["sale_rise"]), ("target_retry", Fraction(".93"), False))

    def test_annual_freeze_retains_original_weights_in_the_rising_subset(self):
        builder = _cohort()
        snapshot = builder.freeze(2022)
        day = date(2022, 2, 1)
        terms = _ticket(4)
        first = snapshot.estimate(day, 100., 1, terms, Decimal(".77"))
        # High rises have mass 60/2 and small rises 60/3. Only the former pay.
        self.assertEqual(first.probability, Fraction(77, 100) * Fraction(3, 5))
        report = first.report()
        self.assertEqual((report["completed"], report["distinct_dates"], report["rises"]), (300, 120, 120))
        self.assertEqual(report["training_years"], [2021])
        self.assertEqual(report["probability_exact"], "231/500")
        self.assertEqual(report["coverage_fraction"], .6)
        self.assertEqual(snapshot.estimate(day, 100., 3, terms, Decimal(".77")).probability, Fraction(77, 100))
        stressed = replace(terms, multiple=2)
        self.assertEqual(snapshot.estimate(day, 100., 3, stressed, Decimal(".77")).probability, first.probability)
        self.assertEqual(snapshot.estimate(day, 100., 1, _ticket(30), Decimal(".77")).probability, 0)
        report["training_years"].clear()
        builder.record(date(2021, 12, 2), date(2021, 12, 30), [], None)
        self.assertEqual(first.report()["training_years"], [2021])
        with self.assertRaises(FrozenInstanceError):
            first.probability = None

    def test_support_includes_non_rises_and_never_imputes_a_missing_input(self):
        for builder, rise in ((_cohort(119), Decimal(1)), (_cohort(rising=False), Decimal(1)),
                              (_cohort(falling=False), Decimal(1)), (_cohort(), None)):
            value = builder.freeze(2022).estimate(date(2022, 2, 1), 100, 1, PLAIN, rise)
            self.assertIsNone(value.probability)
            self.assertIsNone(value.report()["probability"])
            self.assertTrue(value.report()["reasons"])
        with self.assertRaises(ValueError):
            _cohort().freeze(2021)

    def test_exact_tie_is_not_a_win_even_at_very_small_or_large_scales(self):
        for terms in (_ticket(4), replace(PLAIN, bps=10, buy_tax_bps=3, sell_tax_bps=9, multiple=2)):
            for scale in (Decimal(".0001"), Decimal(10000)):
                terms = replace(terms, scale=scale)
                stake = Fraction("99.5") * 7 * Fraction(scale)
                debit = stake * Fraction(1 + terms.slip) * Fraction(1 + terms.buy_cost)
                credit = stake * Fraction(1 - terms.slip) * Fraction(1 - terms.sell_cost)
                tie = (debit + (4 if terms.charges else 0)) / credit
                eps = Fraction(1, 10**60)
                with localcontext() as ctx:
                    ctx.prec = 3
                    got = _clearing_weight((tie - eps, tie, tie + eps), (0, 2, 5, 12), 100, 7, terms)
                    self.assertEqual(got, 7)

    def test_nonlinear_fees_can_reverse_the_order_of_payoffs(self):
        profile = {
            "version": 2, "buy": [{"name": "buy", "bps": 5, "increment": .01, "minimum": .05}],
            "sell": [{"name": "step", "bps": 480, "increment": 10, "maximum": 10},
                     {"name": "tax", "bps": 1000, "increment": .01, "on": ["step"]}],
            "session": [{"name": "fee", "bps": 25, "increment": 1}],
        }
        schedule = ChargeSchedule.compile(profile)
        prices = tuple(map(Decimal, ("1.01", "1.03", "1.04", "1.05", "1.06", "1.25")))
        for multiple in (1, 2):
            for quantity in (1, 2, 100):
                terms = replace(PLAIN, charges=schedule, multiple=multiple)
                opening = Decimal("99.5")
                results = [_reservation_cost(terms, opening * (1 + terms.slip), quantity, opening * ratio)[1] < 0
                           for ratio in prices]
                if quantity == multiple == 1:
                    self.assertEqual(results[2:4], [True, False])
                cumulative = tuple(2**i - 1 for i in range(len(prices) + 1))
                got = _clearing_weight(tuple(map(Fraction, prices)), cumulative, 100, quantity, terms)
                self.assertEqual(got, sum(2**i for i, win in enumerate(results) if win))

    def test_proportional_and_fixed_hurdles_match_independent_cash_reservations(self):
        ratios = tuple(Decimal(i) / 1000 for i in range(1000, 1090))
        prefix = tuple(range(len(ratios) + 1))
        for base in (_ticket(4), replace(PLAIN, bps=31, buy_tax_bps=17, sell_tax_bps=11)):
            for multiple in (1, 2):
                for quantity in (1, 13, 1000):
                    for scale in (Decimal(".01"), Decimal(1)):
                        terms = replace(base, multiple=multiple, scale=scale)
                        opening = Decimal("99.5")
                        entry = opening * (1 + terms.slip)
                        direct = sum(_reservation_cost(terms, entry, quantity, opening * ratio)[1] < 0
                                     for ratio in ratios)
                        got = _clearing_weight(tuple(map(Fraction, ratios)), prefix, 100., quantity, terms)
                        self.assertEqual(got, direct)

    def test_all_mature_watch_signals_before_the_schedule_and_no_late_corrections(self):
        with patch("tests.test_evidence.date", return_value=date(2024, 8, 11)):
            data = fixture(count=460)
        data["listings"][0]["known_at"] = "2024-08-09T00:00:00Z"
        cut = next(i for i, row in enumerate(data["sessions"]) if row["date"].startswith("2026"))
        with TemporaryDirectory() as tmp:
            book, models = Path(tmp) / "book", Path(tmp) / "models.json"
            base = market(data, cut - 2)
            models.write_text(json.dumps(fictional_models(base.as_of)))
            plan = prepare_forecasts(base, book, 2, _digest(["test"]), base.as_of, .5,
                                     cadence=1, horizon_models=models)

            def run():
                view = market(data, cut)
                history = load_forecast_history(view, book, plan["study_id"])
                return build_pools(view, history)

            pools = run()
            report = pools.report()
            json.dumps(report, allow_nan=False)
            self.assertEqual(len(report["pool_id"]), 64)
            for name, horizon in (("swing", 15), ("positional", 90)):
                years = report[name]["by_signal_year"]
                self.assertEqual(years["2025"]["completed"], 0)
                self.assertEqual(years["2026"]["completed"], cut - 252 - horizon)
                self.assertEqual(years["2026"]["through"], data["sessions"][cut - 1]["date"])
            terms = _terms(base, None, 100000)
            day = date.fromisoformat(data["sessions"][cut]["date"])
            self.assertIsNone(pools.estimate("swing", day, 100., 1, terms, Decimal(".8")).probability)
            for invalid in (("swing", base.as_of, 100., 1, terms, Decimal(1)),
                            ("swing", day, 100., True, terms, Decimal(1)),
                            ("swing", day, 100., 1, terms, Decimal("NaN")),
                            ("swing", day, 100., 1, replace(terms, bps=0), Decimal(1))):
                with self.assertRaises(ValueError):
                    pools.estimate(*invalid)
            data["bars"].append(dict(data["bars"][2 * 254], low=80, revision=1,
                                     received_at=data["sessions"][cut]["close"]))
            self.assertEqual(run().report(), report)
