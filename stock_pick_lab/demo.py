"""Fictional daily prices for exercising the whole workflow without a data feed."""

import csv
from collections.abc import Iterator
from datetime import date, timedelta
from itertools import islice
from math import exp, sin, tau
from pathlib import Path
from random import Random

from .data import Bar

DEMO_MARKETS = {
    "india": "INDEX:NIFTY50",
    "us": "INDEX:DEMO_US",
    "uk": "INDEX:DEMO_UK",
    "japan": "INDEX:DEMO_JP",
}
# Use independent deterministic noise for each scenario. Prices are in fixture units.
_PROFILES = {
    "india": ("NSE", 20251231),
    "us": ("XNAS", 20251232),
    "uk": ("XLON", 20251233),
    "japan": ("XTKS", 20251234),
}

# Symbol, starting scale, daily log drift, cycle amplitude, phase, noise, typical volume.
_SERIES = (
    (None, 18000, 0.0005, 0.040, 0.0, 0.006, 0),
    ("ALPHA", 140, 0.0015, 0.068, 0.0, 0.010, 900000),
    ("SPL_FALL", 320, -0.0015, 0.070, 2.6, 0.011, 420000),
    ("SPL_THIN", 65, 0.0013, 0.055, 0.2, 0.009, 800),
    ("SPL_WILD", 182, 0.0003, 0.125, 1.0, 0.055, 700000),
    ("SPL_WAVE", 370, 0.0007, 0.140, 1.1, 0.015, 800000),
    ("SPL_DRIFT", 210, 0.0001, 0.110, 3.7, 0.013, 550000),
    ("SPL_FLAT", 410, 0.0, 0.018, 2.0, 0.007, 430000),
    ("SPL_TURN", 95, 0.0009, 0.090, 5.8, 0.012, 580000),
)
_END = date(2025, 12, 31)
_DAYS = [d for d in (_END - timedelta(days=i) for i in reversed(range(630))) if d.weekday() < 5]


def _generate(market: str) -> Iterator[Bar]:
    venue, seed = _PROFILES[market]
    index = DEMO_MARKETS[market].split(":")[1]
    rng = Random(seed)
    previous = {}
    shocks = {}
    for i, day in enumerate(_DAYS):
        common_move = rng.uniform(-0.006, 0.006)
        for symbol, base, drift, amplitude, phase, noise, volume in _SERIES:
            cycle = amplitude * sin(tau * i / 150 + phase)
            shocks[symbol] = 0.7 * shocks.get(symbol, 0) + rng.uniform(-noise, noise)
            close = base * exp(drift * i + cycle + common_move + shocks[symbol])
            opening = previous.get(symbol, close) * (1 + rng.uniform(-noise, noise) / 2)
            high = max(opening, close) * (1 + rng.random() * noise)
            low = min(opening, close) * (1 - rng.random() * noise)
            prices = [round(x, 2) for x in (opening, high, low, close)]
            shares = round(volume * rng.uniform(0.6, 1.5))
            yield Bar(day, venue if symbol else "INDEX", symbol or index, *prices, shares)
            previous[symbol] = close


_MARKERS = {s for s, *_ in _SERIES if s and s.startswith("SPL_")}
# ALPHA and NIFTY50 alone are ambiguous. Compare actual early rows for these slices.
_SIGNATURES = {bar for name in DEMO_MARKETS for bar in islice(_generate(name), len(_SERIES) * 5)}


def is_demo(bars: list[Bar]) -> bool:
    """Flag demo symbols or exact early demo bars, including in mixed data."""
    return any(bar.symbol in _MARKERS or bar in _SIGNATURES for bar in bars)


def write_demo(output: Path, market: str = "india") -> dict:
    """Write 90 weekday weeks, ignoring exchange holidays, to a new file."""
    if market not in DEMO_MARKETS:
        raise ValueError(f"unknown demo market, choose from {', '.join(DEMO_MARKETS)}")
    with Path(output).open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("date", "exchange", "symbol", "open", "high", "low", "close", "volume"))
        for b in _generate(market):
            prices = [f"{x:.2f}" for x in (b.open, b.high, b.low, b.close)]
            writer.writerow([b.date, b.exchange, b.symbol, *prices, b.volume])

    return {
        "synthetic": True,
        "market": market,
        "exchange": _PROFILES[market][0],
        "sessions": len(_DAYS),
        "listings": len(_SERIES) - 1,
        "benchmark": DEMO_MARKETS[market],
        "rows": len(_DAYS) * len(_SERIES),
        "first_date": _DAYS[0].isoformat(),
        "last_date": _DAYS[-1].isoformat(),
        "output": str(output),
    }
