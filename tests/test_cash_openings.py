"""Opening features must compare quotes in the same exact share units."""

import unittest
from dataclasses import replace
from decimal import Decimal, Inexact, localcontext
from math import inf, nextafter

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.cash_replay import _features, _view
from tests.test_horizon_sale import action, bar, history, inputs


def opening_history(close, opening, factor, before, after, *, dividend=False):
    data = history()
    # Of the 20 transitions, only the opening at -9 and the split itself
    # can have a gap. The final close moves to give the series volatility.
    for i in range(-20, -5):
        bar(data, i, open=opening if i == -9 else close, low=96, high=101,
            close=before if i == -6 else close)
    action(data, -5, kind="split", numerator=factor, denominator=1)
    if dividend:
        action(data, -2, kind="dividend", amount=.2)
    for i in range(-5, 1):
        level = after - (.2 if dividend and i >= -2 else 0)
        bar(data, i, open=level, close=level if i else level + .55, low=level - .1, high=level + .6)
    market, row, day, _, ordinary, *_ = inputs(data)
    view = _view(market, day)
    return view, view.signal_series(199), row, ordinary


class CashOpeningTests(unittest.TestCase):
    @research_arithmetic()
    def test_raw_floor_and_slipped_ceiling_are_inclusive(self):
        # At five basis points of slippage, 100.50 * 1.0005 == 100.05 * 1.005.
        for close, limit, factor, before, after, outside in (
            (100, 99.5, 3, 99, 33, -inf),
            (100.05, 100.5, 7, 98, 14, inf),
        ):
            for dividend in (False, True):
                for quote, count in ((nextafter(limit, outside), 19), (limit, 20), (nextafter(limit, -outside), 20)):
                    with self.subTest(limit=limit, quote=quote, dividend=dividend):
                        args = opening_history(close, quote, factor, before, after, dividend=dividend)
                        prior = Decimal(str(close))
                        distance = abs(Decimal(str(quote)) - prior) / prior
                        expected = (Decimal(count - 10) / 5, Decimal("3.8"), distance * 5)
                        self.assertEqual(_features(*args)[1][:3], expected)

    def test_ex_date_gap_survives_a_display_tie(self):
        # The reported open 33.333333333333336 is slightly above 100/3.
        args = opening_history(100, 100, 3, 100, 100 / 3)
        with localcontext(prec=4) as ctx:
            ctx.clear_flags()
            ctx.traps[Inexact] = True
            self.assertEqual(_features(*args)[1][:3], (Decimal(2), Decimal("3.8"), Decimal("4e-16")))
            self.assertFalse(ctx.flags[Inexact])

    def test_adjusted_open_must_match_the_original_quote(self):
        view, signals, row, ordinary = opening_history(100, 99.5, 3, 99, 33)
        bars = signals[row["ticker"]]
        day = view.sessions[-10]
        bars[day] = replace(bars[day], open=nextafter(bars[day].open, inf))
        with self.assertRaisesRegex(ValueError, "Inconsistent adjusted price"):
            _features(view, signals, row, ordinary)
