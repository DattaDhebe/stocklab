"""Every label must use the correct vintage and the original ordinary shortlist."""

import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.cash_replay import _bought, _features, _outcome, _project, _view
from stock_pick_lab.economics import _size
from tests import test_cash_fit, test_horizon_replay
from tests.test_horizon_sale import bar, history, inputs


def order(data, multiple=1):
    view, row, day, period, model, capital, levels = inputs(data, multiple)
    row["levels"] = levels
    plan = _size(view, row, day, model, Decimal(capital) / 10, Decimal(capital) / 200)
    return view, row, day, period, model, plan


class CashOrderTests(unittest.TestCase):
    def test_late_correction_cannot_relabel_the_opening_decision(self):
        data = history()
        quote = data["bars"][400]
        data["bars"].append(dict(quote, revision=1, open=115, high=116,
                                 received_at=data["sessions"][201]["open"]))
        view, row, day, period, model, plan = order(data)
        first = _view(view, period[0])
        self.assertEqual(_bought(first, row, day, period[0], model, plan), 1)
        self.assertEqual(_outcome(view, row, day, period, model, plan, False),
                         ("unfilled", "open_gap", None, None))

    def test_disputed_observations_never_create_zero_or_positive_cash(self):
        data = history()
        del data["bars"][400]
        view, row, day, period, model, plan = order(data)
        self.assertIsNone(_bought(_view(view, period[0]), row, day, period[0], model, plan))
        self.assertEqual(_outcome(view, row, day, period, model, plan, False)[0], "unresolved")
        data = history()
        bar(data, 2, high=109)
        args = order(data)
        view, row, _, period, *_ = args
        bars = view.series[row["ticker"]]
        last = bars[period[-1]]
        for invalid in (True, 0, 100.0, 2**53):
            bars[period[-1]] = replace(last, volume=invalid)
            self.assertEqual(_outcome(*args, False), ("unresolved", "invalid_raw_quote", None, None))
        bars[period[-1]] = replace(last, volume=2**53 - 1)
        self.assertEqual(_outcome(*args, False)[:2], ("completed", "target"))

    @research_arithmetic()
    def test_remove_both_slips_for_training_but_keep_net_charges(self):
        data = history()
        bar(data, 15, close=101)
        values = [_outcome(*order(data, multiple), True) for multiple in (1, 2)]
        self.assertEqual([r[3] for r in values], [Decimal(".01")] * 2)
        self.assertGreater(values[0][2], values[1][2])
        self.assertLess(values[0][2], 9)

    @research_arithmetic()
    def test_band_uses_twenty_transitions_and_rejects_inexact_raw_share_counts(self):
        view, row, day, _, model, _ = order(history())
        original = _view(view, day)
        bars = original.signal_series(199)
        price, opening = _features(original, bars, row, model)
        # The first transition steps up to 100, the next 19 open flat.
        previous = Decimal(str(bars[row["ticker"]][original.sessions[-21]].close))
        self.assertEqual(opening[:4], (2, Decimal("3.8"), (100 - previous) / previous * 5, price[3]))
        raw = original.series[row["ticker"]]
        raw[day] = replace(raw[day], volume=2**53)
        with self.assertRaisesRegex(ValueError, "cash order history"):
            _features(original, bars, row, model)

    @research_arithmetic()
    def test_real_regression_lists_do_not_refill_or_change_under_stress(self):
        normal, doubled = order(history())[4], order(history(), 2)[4]
        fits = {name: test_cash_fit.CashFitTests().training() for name in ("normal", "doubled")}
        for fit in fits.values():
            fit.begin(date(2025, 1, 1))
        features = ((Decimal(0),) * 6,) * 2
        orders = [({"close": 100}, rank, features, {"normal": {"quantity": n}, "doubled": {"quantity": m}})
                  for rank, n, m in ((1, 100, 0), (2, 0, 0), (3, 100, 90), (None, 100, 90))]
        result = _project(orders, fits, {"normal": normal, "doubled": doubled}, Decimal(-1))
        self.assertEqual([r[-1]["direct"] for r in result], [True, False, True, False])
        self.assertFalse(any(r[-1]["participation"] for r in result))
        self.assertIsNone(result[0][-2]["doubled"])
        self.assertIsNotNone(result[-1][-2]["doubled"])


class CashExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(cls.case.doCleanups)
        cls.case.setUp()
        cls.case.create("participation")
        demo = cls.case.demo
        cls.args = ("--participation-panel", demo["participation_panel"],
                    "--cash-from", demo["cash_from"], "--release-before", demo["release_before"])

    def test_whole_dates_and_review_identity_do_not_depend_on_detail_limit(self):
        result = self.case.replay(*self.args)["participation_cash"]
        json.dumps(result, allow_nan=False)
        hidden = self.case.replay(*self.args, "--detail-limit", "0", "--participation-pin",
                                  result["participation"]["digest"])["participation_cash"]
        self.assertEqual(result["review_id"], hidden["review_id"])
        self.assertEqual(hidden["swing"]["details"], [])
        self.assertEqual(hidden["swing"]["details_omitted"], 6)
        self.assertTrue(result["participation"]["synthetic"])
        self.assertEqual(result["participation"]["covered_dates"], 30)
        self.assertEqual(result["positional"]["withheld_dates"], 5)
        self.assertEqual(result["positional"]["released"]["normal"]["dates"], 1)
        for name in ("swing", "positional"):
            self.assertEqual(result[name]["status"], "insufficient_evidence")
            self.assertEqual(result[name]["released"], hidden[name]["released"])
        sample = result["swing"]["released"]["normal"]
        self.assertEqual(sample["top_3"]["orders"], 18)
        self.assertGreater(sample["full_pool"]["orders"], 18)
        self.assertEqual(sample["top_3"]["scored"], 0)
        self.assertIsNone(sample["direct"]["net_cash"])
        self.assertIsNone(sample["passed"])

    def test_pending_dates_and_pre_evaluation_dates(self):
        args = (*self.args[:2], "--cash-from", "2025-08-21", "--release-before", "2025-08-25")
        result = self.case.replay(*args, day="2025-08-27")["participation_cash"]["swing"]
        self.assertEqual((result["training_dates"], result["withheld_dates"]), (1, 2))
        later = result["later"]
        self.assertEqual(later["states"], {"pending": 3})
        self.assertTrue(later["normal"]["incomplete"])
        self.assertIsNone(later["normal"]["passed"])
        self.assertIsNone(result["details"][-1]["orders"][0]["normal"]["purchased_at_first_close"])

    def test_original_reservations_are_verified_again_before_settlement(self):
        from stock_pick_lab.cash_replay import _freeze
        calls = 0

        def changed(*args):
            nonlocal calls
            calls += 1
            prepared, pin = _freeze(*args)
            return prepared, pin if calls <= 6 else "changed"

        with patch("stock_pick_lab.cash_replay._freeze", changed), self.assertRaisesRegex(ValueError, "proposal"):
            self.case.replay(*self.args)
