"""Funded stop prices on synthetic sessions with known opening auctions and lows."""

import unittest
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizon_position import HorizonPosition
from stock_pick_lab.horizon_sale import _Position
from tests.test_horizon_position import reserved, session
from tests.test_horizon_sale import LEVELS, action, bar, history


def _book(data, *, multiple=1, levels=LEVELS, adverse=False, **options):
    view, (row, signal, period, terms, _, _) = reserved(data, multiple, levels=levels)
    book = Account(Decimal(100000), terms, "rank", adverse, {}, "original", 0, **options)
    start = session(view, 0)
    book.close(start)
    book.reserve(start, [dict(row, rank=1, levels=levels, original="kept", expected_gross=.1)], period, {})
    assert len(book.lots) == 1
    return book, view, (signal.isoformat(), row["ticker"], row["issuer"])


class IntradayStopTests(unittest.TestCase):
    def test_stop_cannot_use_a_substituted_low_or_opening(self):
        original = _Position.try_exit
        data = history()
        bar(data, 2, open=94, low=89)
        for options, altered in (({"adverse": True}, {"low": 81}), ({}, {"open": 95}),
                                 ({"intraday_stop": True}, {"open": 97})):
            def substitute(position, observed, *args, altered=altered, **kwargs):
                return original(position, replace(observed, **altered), *args, **kwargs)

            with self.subTest(options=options):
                book, view, _ = _book(data, **options)
                book.close(session(view, 1))
                with patch.object(_Position, "try_exit", substitute), self.assertRaises(ValueError):
                    book.close(session(view, 2))
                self.assertFalse(book.sales)
                self.assertFalse(book.stop_fills)

    def test_only_intraday_touches_receive_the_extra_stress(self):
        for opening, category, regular, stressed in ((99, "intraday", 96, 89), (96, "at_open", 96, 96),
                                                      (94, "gap", 94, 94)):
            data = history()
            bar(data, 2, open=opening, low=89)
            for multiple in (1, 2):
                for options, expected in (({}, regular), ({"intraday_stop": True}, stressed), ({"adverse": True}, 89)):
                    with self.subTest(opening=opening, multiple=multiple, options=options):
                        book, view, key = _book(data, multiple=multiple, **options)
                        book.close(session(view, 1))
                        self.assertFalse(book.stop_fills)
                        book.close(session(view, 2))
                        sale, = book.sales
                        self.assertEqual(sale["reason"], "stop")
                        self.assertEqual(sale["exit"], float(expected * (1 - book.terms.slip)))
                        self.assertEqual(book.stop_fills, {key: (category, 96, opening, 89)})
                        self.assertTrue(all(type(v) is Fraction for v in book.stop_fills[key][1:]))

    def test_split_and_fractional_trigger_use_exact_adjusted_levels(self):
        data = history()
        action(data, 2, kind="split", numerator=2, denominator=1)
        bar(data, 2, open=48, high=52, low=45, close=50)
        stop = Fraction(96) - Fraction(1, 10**20)
        book, view, key = _book(data, levels=(stop, 300 - 2 * stop), intraday_stop=True)
        book.close(session(view, 1))
        book.close(session(view, 2))
        self.assertEqual(book.stop_fills, {key: ("intraday", stop / 2, 48, 45)})
        self.assertEqual(book.sales[0]["exit"], 44.9775)

    def test_same_day_limits_and_capacity_use_only_the_current_session(self):
        for changed, blocked in (({}, None), ({"limit_down": 90, "limit_up": 110}, "price_limit"),
                                 ({"volume": 15000}, "volume")):
            data = history()
            bar(data, 1, low=90, **changed)
            book, view, key = _book(data, intraday_stop=True)
            prefix = dict(data, sessions=data["sessions"][:201], bars=data["bars"][:402])
            book.close(Evidence(_Manifest(prefix), view.sessions[200], None).market())
            if blocked:
                self.assertEqual(book.halt["attempt"]["blocked_by"], blocked)
                self.assertFalse(book.sales)
                self.assertFalse(book.stop_fills)
            else:
                self.assertEqual(book.stop_fills, {key: ("intraday", 96, 100, 90)})
                self.assertEqual(book.sales[0]["exit"], 89.955)

    def test_no_stop_fill_for_a_refusal_or_opening_target(self):
        for day, price, count in ((1, 102, 0), (2, 109, 1)):
            data = history()
            bar(data, day, open=price, low=89, high=110)
            book, view, _ = _book(data, intraday_stop=True)
            for i in range(1, day + 1):
                book.close(session(view, i))
            self.assertFalse(book.stop_fills)
            self.assertEqual(len(book.sales), count)
            if count:
                self.assertEqual(book.sales[0]["reason"], "target")

    def test_late_intraday_low_never_backfills_a_blocked_session(self):
        data = history()
        bar(data, 2, low=87, received_at=data["sessions"][202]["open"])
        book, view, _ = _book(data, intraday_stop=True)
        for day in (1, 2, 3):
            book.close(session(view, day))
        self.assertEqual(book.halt["reason"], "missing_session")
        self.assertEqual(book.halt["date"], data["sessions"][201]["date"])
        self.assertFalse(book.sales)
        self.assertFalse(book.stop_fills)

    def test_gap_uses_its_auction_even_when_the_later_low_hits_the_limit(self):
        data = history()
        bar(data, 2, open=94, low=90, limit_down=90, limit_up=110)
        book, view, key = _book(data, intraday_stop=True)
        book.close(session(view, 1))
        book.close(session(view, 2))
        self.assertEqual(book.stop_fills, {key: ("gap", 96, 94, 90)})
        self.assertEqual(book.sales[0]["exit"], 93.953)

    def test_flags_are_exclusive_booleans(self):
        data = history()
        _, args = reserved(data)
        for options in ({"adverse": True, "intraday_stop": True}, {"intraday_stop": 1}, {"adverse": 0}):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    _book(data, **options)
                with self.assertRaises(ValueError):
                    HorizonPosition(*args, **options)
