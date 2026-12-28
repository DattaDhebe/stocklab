"""A printed float can lose the final digit of an exact ATR risk boundary."""

import unittest
from datetime import date
from decimal import Decimal, Inexact, localcontext
from math import inf, nextafter

from stock_pick_lab.economics import (
    _Portfolio,
    _size,
    _terms,
    capture_choices,
    evaluate_choices,
    paper_plan,
)
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.levels import research_levels
from stock_pick_lab.pick_affordability import select_affordable
from stock_pick_lab.research import Market, protection_levels
from stock_pick_lab.shortlist import _direction
from tests.test_evidence import fixture

_CLOSE = 1.120560000002001
_OPEN = 1.120000000002  # Slippage of 5 basis points takes the opening exactly to the close.
_TICKER = "XNAS:007.A"


def _market(opening=_OPEN, *, split=True, widen=False, round_up=False, entry_boundary=False):
    data = fixture(count=205)
    sessions = data["sessions"]
    signal = Decimal("1.120560000004002") if round_up else Decimal(str(_CLOSE))
    if entry_boundary:
        signal = Decimal(str(_OPEN))
    if split:
        data["actions"] = [{"ticker": _TICKER, "issuer": "CITY", "ex_date": sessions[197]["date"],
                            "known_at": sessions[195]["close"], "kind": "split", "numerator": 2, "denominator": 1}]
    for i, bar in enumerate(data["bars"][::2]):
        scale = 2 if split and i < 197 else 1
        close = float(signal) if i >= 185 else round(_CLOSE - .001 * (185 - i), 5)
        # 13 ranges of .04, then a final range making 2 * ATR exactly 10% of close.
        high = float(signal + Decimal(".04")) if i < 199 else close
        low = float(signal * Decimal(".3") + Decimal(".52")) if i == 199 else close
        if i == 199 and entry_boundary:
            low = .8595280000006063  # Stop equals 90% of the slipped opening.
        if i == 199 and widen:
            low = nextafter(low, 0)
        if i > 199:
            high, low = 1.17, 1.1
        if round_up and i == 201:
            low = float(signal * Decimal(".9"))
        bar.update(open=opening if i == 200 else close * scale, close=close * scale,
                   high=high * scale, low=low * scale, volume=200000)
    return Evidence(_Manifest(data), date.fromisoformat(sessions[-1]["date"]), None).market()


class StopPrecisionTests(unittest.TestCase):
    def test_exact_atr_survives_the_printed_stop_and_maximum_reservation_price(self):
        plain = _market(split=False)
        csv = Market(list(plain.series[_TICKER].values()), plain.sessions[199])
        for view in (csv, _market().at(199).market()):
            with self.subTest(view=type(view).__name__):
                window = view.signal_series(199) if hasattr(view, "signal_series") else view.series
                exact, _ = protection_levels([window[_TICKER][day] for day in view.sessions[-15:]], 2)
                row, = view.candidates(199)
                self.assertEqual(row["status"], "WATCH")
                self.assertEqual(exact, Decimal(str(_CLOSE)) * Decimal(".9"))
                self.assertLess(Decimal(str(row["stop"])), exact)
                with localcontext(prec=4) as ctx:
                    ctx.traps[Inexact] = True
                    frozen, = capture_choices(view)["choices"]
                    funded = paper_plan(view, _TICKER, gross_move_pct=1)
                    levels = research_levels(view, row, 199)
                for plan in (frozen, funded, levels):
                    self.assertEqual(plan["reason"], "conditional_open")
                    self.assertGreater(plan["quantity"], 0)
                self.assertGreater(funded["maximum_fill"], row["close"])
                self.assertEqual(funded["cost_sensitivity"]["doubled"]["status"], "illustration")
                # At an unslipped opening equal to the close, execution is too risky.
                self.assertEqual(levels["scenarios"]["normal"]["bull"]["reason"], "entry_risk")

    def test_slipped_opening_and_signal_are_checked_independently(self):
        for opening, reason, direction in ((nextafter(_OPEN, 0), "time", "rise"), (_OPEN, "time", "flat"),
                                            (nextafter(_OPEN, inf), "entry_risk", "unfilled")):
            with self.subTest(opening=opening):
                view = _market(opening)
                rows = view.candidates(199)
                terms = _terms(view, None, 100000)
                period = view.sessions[200:]
                record = capture_choices(view, index=199)
                self.assertEqual(record["choices"][0]["reason"], "conditional_open")
                self.assertEqual(_direction(view, rows[0], view.sessions[199], period, terms), direction)
                outcome, = evaluate_choices(view, record)["outcomes"]
                self.assertEqual(outcome["reason"], reason)
                funded, = _Portfolio(100000).step(view, 199, period, rows, terms, view.signal_series(199), view.at(204))
                self.assertEqual(funded.reason, reason)

    def test_unverified_or_altered_boundary_does_not_rescue_a_wide_stop(self):
        view = _market()
        row, = view.candidates(199)
        other = _market(widen=True)
        self.assertIn("invalid_or_wide_stop", other.candidates(199)[0]["reasons"])
        for market, candidate in ((other, row), (view, dict(row, issuer="OTHER")),
                                  (view, dict(row, stop=nextafter(row["stop"], 0)))):
            with self.subTest(issuer=candidate["issuer"], stop=candidate["stop"]):
                plan = _size(market, candidate, market.sessions[199], _terms(market, None, 100000), Decimal(10000))
                self.assertEqual(plan["reason"], "invalid_stop")
                self.assertEqual(plan["quantity"], 0)

    def test_rounded_up_stop_is_not_a_touch_when_the_low_stays_above_the_exact_stop(self):
        view = _market(round_up=True)
        record = capture_choices(view, index=199)
        plan, = record["choices"]
        low = view.series[_TICKER][view.sessions[201]].low
        self.assertEqual(low, plan["stop"])
        self.assertGreater(Decimal(str(low)), Decimal(str(plan["close"])) * Decimal(".90"))
        outcome, = evaluate_choices(view, record)["outcomes"]
        self.assertEqual(outcome["reason"], "time")

    def test_smaller_illustrative_orders_use_the_same_protected_opening(self):
        market = _market(entry_boundary=True).at(199).market()
        row, = market.candidates(199)
        terms = _terms(market, None, 100000)
        levels = research_levels(market, row, 199, gross_move_pct=1)
        normal = levels["scenarios"]["normal"]["bull"]
        self.assertEqual(normal["status"], "illustration")
        self.assertEqual(levels["scenarios"]["custom"]["normal"]["status"], "illustration")
        self.assertEqual(levels["scenarios"]["doubled"]["bull"]["reason"], "entry_risk")
        match = {"ticker": _TICKER, "issuer": "CITY", "current": {"screen_status": "WATCH", "direction": "rise"}}
        _, review = select_affordable([match], 1, terms, 1, lambda symbol: levels, {}, None, market, {_TICKER: (row,)})
        item, = review["reviews"]
        self.assertEqual(item["reason"], "reference_feasible")
        self.assertAlmostEqual(item["net_at_target"], normal["net_pnl"] / levels["quantity"])
