"""Cross-check benchmark diagnostics at strict price and volatility boundaries."""

import unittest
from decimal import Decimal, Inexact, localcontext
from math import nextafter

from stock_pick_lab.market_conditions import market_conditions
from stock_pick_lab.research import Market
from tests.test_market_conditions import _price, _quotes, _view, dual


class MarketPrecisionTests(unittest.TestCase):
    def test_benchmark_and_sector_growth_match_across_quote_scales_and_detect_neighbours(self):
        data = dual(count=253)
        stock = data["listings"][0]["ticker"]
        data["listings"][0]["sector_index"] = data["market_index"]
        for ticker, start, end in ((stock, 100, 110), (data["benchmark"], 11, 12.1),
                                   (data["market_index"], 100, 110)):
            bars = _quotes(data, ticker)
            _price(bars[-64], start)
            _price(bars[-1], end)
        for close in (110., nextafter(110., 0), nextafter(110., 111)):
            _price(_quotes(data, stock)[-1], close)
            dated = _view(data)
            raw = Market(list(dated.evidence.raw_bars), dated.as_of, data["benchmark"])
            # Both indices grew exactly 10%, giving a break-even stock price of 110.
            with localcontext(prec=100):
                expected = float(100 * (Decimal(str(close)) - 110) / 110)
            with self.subTest(close=close), localcontext(prec=4) as ctx:
                ctx.traps[Inexact] = True
                report = dated.analyze(stock)["features"]
                self.assertEqual(report["sector_relative_strength_63_pct"], expected)
                self.assertEqual(report["relative_strength_63_pct"], expected)
                self.assertEqual(raw.analyze(stock)["features"]["relative_strength_63_pct"], expected)

    def test_benchmark_volatility_matches_independent_decimal_bands_in_both_reports(self):
        data = dual(count=253)
        prices = _quotes(data, data["benchmark"])
        # Binary division reverses the first two classifications. The last
        # four results display exactly 1.5 or 2 on either side of each limit.
        cases = ((.01, .01015113064615719), (.03, .030606040200802674),
                 (.049, .04974054016617023), (.186, .18881103001852373),
                 (.074, .07549489916197993), (.105, .10712114070280936))
        for low, high in cases:
            with self.subTest(low=low, high=high):
                for i, bar in enumerate(prices):
                    _price(bar, low if i % 2 else high)
                # Ten positive and ten negative moves of equal size have zero
                # mean and a population deviation equal to one upward move.
                with localcontext(prec=100):
                    pct = 100 * (Decimal(str(high)).ln() - Decimal(str(low)).ln())
                if pct > 2:
                    expected = ("high", "cash", 0.0)
                elif pct > Decimal("1.5"):
                    expected = ("elevated", "reduced", 0.5)
                else:
                    expected = ("normal", "unchanged", 1.0)
                market = _view(data)
                with localcontext(prec=4) as ctx:
                    ctx.traps[Inexact] = True
                    regime = market.overview()["regime"]
                    index = market_conditions(market, 252)["indices"]["benchmark"]
                self.assertTrue(index["above_sma200"])
                self.assertEqual(regime["sma200_bounds_pct"], [100, 100])
                self.assertEqual((index["volatility_band"], regime["diagnostic"],
                                  regime["reference_multiplier"]), expected)
                self.assertEqual(index["log_volatility_20_pct"], float(pct))
                self.assertEqual(regime["benchmark_daily_volatility_20_pct"], float(pct))
                self.assertFalse(regime["applied"])

    def test_strict_benchmark_and_breadth_checks_survive_displayed_mean_ties(self):
        data = dual(count=253)
        for row in data["bars"]:
            _price(row, 100)
        for earlier in (nextafter(100., 0), 100., nextafter(100., 101)):
            for ticker in (data["benchmark"], data["market_index"], data["listings"][0]["ticker"]):
                _price(_quotes(data, ticker)[-2], earlier)
            with self.subTest(earlier=earlier):
                market = _view(data)
                current = market_conditions(market, 252)
                summary = market.overview()
                above = earlier < 100
                for n in (50, 200):
                    for row in current["indices"].values():
                        self.assertEqual(row[f"sma{n}"], row["close"])
                        self.assertIs(row[f"above_sma{n}"], above)
                    self.assertEqual(current["breadth"][f"above_sma{n}"], int(above))
                    self.assertEqual(summary["breadth_at_last_session"][f"sma{n}"]["above"], int(above))
                self.assertEqual(current["status"], "allowed" if above else "refused")
                self.assertEqual(summary["regime"]["diagnostic"], "unchanged" if above else "cash")
