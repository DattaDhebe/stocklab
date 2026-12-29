"""Synthetic adjusted histories for the standing-position correlation gate."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from stock_pick_lab import economics
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_horizon_allocation import holding, market, offer, plans
from tests.test_horizon_funding import market as from_evidence
from tests.test_shared_limits import fund


def histories(venue="XNAS", zone="America/New_York", currency="USD", *, split=False):
    data = fixture(venue, zone, currency, count=128)
    stock, data["bars"] = data["bars"][::2], data["bars"][1::2]
    template, = data["listings"]
    data["listings"] = []
    # Opposite cycles distinguish a signed correlation cap from an absolute one.
    for name, direction in (("A", 1), ("H", -1)):
        ticker = f"{venue}:{name}"
        data["listings"].append(dict(template, ticker=ticker, issuer=name, sector=name))
        for i, bar in enumerate(stock):
            scale = 2 if split and name == "A" and i < 64 else 1
            price = (100 + direction * ((127 - i) % 2)) / scale
            data["bars"].append(dict(bar, ticker=ticker, issuer=name, open=price, close=price,
                                     low=price - 1, high=price + 1, volume=301 if scale == 2 else 300000))
    if split:
        data["actions"].append({"ticker": f"{venue}:A", "issuer": "A", "kind": "split",
                                "numerator": 1, "denominator": 2,
                                "known_at": data["sessions"][63]["decision"],
                                "ex_date": data["sessions"][64]["date"]})
    return data


class CorrelationHistoryTests(unittest.TestCase):
    def assert_unknown(self, view, row, standing):
        plan, = plans(view, [row], [standing])
        self.assertEqual((plan["quantity"], plan["reason"]), (0, "correlation_unknown"))

    def test_inactive_session_on_either_side_withholds_only_additional_exposure(self):
        for venue, zone, currency in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                                      ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            row, standing = offer(ticker=f"{venue}:A"), holding(ticker=f"{venue}:H")
            baseline = from_evidence(histories(venue, zone, currency))
            self.assertGreater(plans(baseline, [row], [standing])[0]["quantity"], 0)
            first = plans(baseline, [row])
            for side in (row, standing):
                for locked in (True, False):
                    with self.subTest(venue=venue, ticker=side["ticker"], locked=locked):
                        data = histories(venue, zone, currency)
                        bar = next(b for b in data["bars"] if b["ticker"] == side["ticker"]
                                   and b["date"] == data["sessions"][64]["date"])
                        if locked:
                            bar.update(low=bar["close"], high=bar["close"])
                        else:
                            bar["volume"] = 0
                        view = from_evidence(data)
                        self.assertEqual(plans(view, [row]), first)
                        self.assert_unknown(view, row, standing)

    def test_adjusted_prices_and_volume_must_describe_a_valid_session(self):
        view = market()
        day = view.sessions[51]
        series = view.signal_series(127)
        bars = series["XNAS:H"]
        valid = bars[day]
        with patch.object(view, "signal_series", return_value=series):
            for field in ("open", "high", "low", "close", "volume"):
                for value in (True, "100", None, float("nan"), float("inf"), -1):
                    with self.subTest(field=field, value=value):
                        bars[day] = replace(valid, **{field: value})
                        self.assert_unknown(view, offer(), holding())
            for changes in ({"open": valid.low - 1}, {"close": valid.high + 1}, {"low": 0},
                            {"date": view.sessions[50]}):
                with self.subTest(changes=changes):
                    bars[day] = replace(valid, **changes)
                    self.assert_unknown(view, offer(), holding())

    def test_exactly_127_aligned_sessions_are_required(self):
        view = market()
        series = view.signal_series(127)
        original = plans(view, [offer()], [holding()])
        with patch.object(view, "signal_series", return_value=series):
            for name in ("XNAS:A", "XNAS:H"):
                del series[name][view.sessions[0]]
            self.assertEqual(plans(view, [offer()], [holding()]), original)
            del series["XNAS:A"][view.sessions[1]]
            self.assert_unknown(view, offer(), holding())
            del series["XNAS:H"][view.sessions[1]]
            self.assert_unknown(view, offer(), holding())
        self.assert_unknown(view.at(125).market(), offer(), holding())

    def test_fractional_volume_after_a_reverse_split_still_supports_correlation(self):
        view = from_evidence(histories(split=True))
        self.assertEqual(view.signal_series(127)["XNAS:A"][view.sessions[63]].volume, 150.5)
        self.assertGreater(plans(view, [offer()], [holding()])[0]["quantity"], 0)

    def test_signed_cap_accepts_exactly_point_eight_and_negative_correlation(self):
        # Ten pairs of +50% and -50% give zero-mean returns. Reversing one
        # pair reduces the correlation from 1 to .8, reversing all gives -1.
        for reversals in (0, 1, 10):
            data = histories()
            for name in ("A", "H"):
                price = 1024
                rows = [bar for bar in data["bars"] if bar["issuer"] == name]
                for i, bar in enumerate(rows):
                    if i >= 108:
                        reverse = name == "H" and i < 108 + 2 * reversals
                        price *= .5 if (i % 2 == 1) != reverse else 1.5
                    bar.update(open=price, close=price, low=price - 1, high=price + 1)
            plan, = plans(from_evidence(data), [offer(close=price, stop=price - 1)], [holding()])
            self.assertEqual(plan["reason"], "conditional_open" if reversals else "correlation_limit")

    def test_shared_funding_checks_both_histories_before_adding_a_second_name(self):
        for ticker in ("XNAS:A", "XNAS:B"):
            for change in ({"volume": 0}, {"low": 100, "high": 100}, {"volume": True}, {"open": 103}):
                with self.subTest(ticker=ticker, change=change):
                    tape = Tape(names=("A", "B"))
                    tape.edit(-11, "XNAS:A", close=101)
                    tape.edit(-21, "XNAS:B", close=101)
                    tape.edit(-127, ticker, **change)
                    tape.edit(-126, ticker, volume=.5)
                    valid = fund(tape, economics._Portfolio(100000), tape.rows, tape.series)
                    self.assertEqual([r.reason for r in valid], ["time", "time"])
                    tape.edit(-126, ticker, **change)
                    blocked = fund(tape, economics._Portfolio(100000), tape.rows, tape.series)
                    self.assertEqual([r.reason for r in blocked], ["time", "correlation_unknown"])

    def test_positive_price_ratio_rounding_to_a_total_loss_cannot_support_correlation(self):
        self.assertIsNone(economics._moves((1e12, 1e-8)))
        self.assertIsNone(economics._moves((1e300, 1e-300)))
        self.assertEqual(economics._moves((1, 2**-53)), (2**-53 - 1,))
