"""Fictional weekday evidence for an annual stop-distance study."""

import json
from datetime import date, datetime, timedelta
from math import sin, tau
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .demo import _PROFILES, _TERMS, DEMO_MARKETS

_START = date(2020, 11, 2)
_BASE = date(2024, 12, 31)
_HOLDOUT = date(2026, 1, 1)
_WINDOWS = 6

# Symbol, initial local value, cycle length, amplitude, phase and daily range padding.
# Use the same processes on both sides of the year boundary.
_STOCKS = (
    ("SPL_WAVE", 39, 13, .007, .1, .00014),
    ("SPL_DRIFT", 32, 17, .0045, .6, .0006),
    ("SPL_TURN", 43, 23, .0055, .8, .005),
)


def _weekdays():
    day = _START
    remaining = 1 + 5 * _WINDOWS
    while remaining:
        if day.weekday() < 5:
            yield day
            if day > _BASE:
                remaining -= 1
        day += timedelta(days=1)


def write_stop_demo(output: Path, venue: str) -> dict:
    """Create a new local evidence file with no fitted model, labels or forecasts."""
    from .study import _outside_forecast_book

    if not isinstance(venue, str) or venue not in _PROFILES:
        raise ValueError("Choose us, uk, japan or india")
    _outside_forecast_book(output)
    exchange, _ = _PROFILES[venue]
    timezone, opening, closing, currency, scale, lot, costs = _TERMS[venue]
    try:
        zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError:
        raise ValueError("Missing time zone database. Install tzdata.") from None

    calendar = datetime.combine(_START, opening, zone) - timedelta(days=1)
    review = {
        "calendar_received_at": (calendar - timedelta(minutes=10)).isoformat(),
        "calendar_known_at": calendar.isoformat(),
        "calendar_expires_at": datetime.combine(_HOLDOUT, opening, zone).isoformat(),
    }
    listings, sessions, bars = [], [], []
    benchmark = DEMO_MARKETS[venue]
    processes = [(benchmark, 1000, 31, .002, .2, .001)]
    for symbol, initial, cycle, amplitude, phase, padding in _STOCKS:
        ticker = f"{exchange}:{symbol}"
        processes.append((ticker, initial / scale, cycle, amplitude, phase, padding))
        listings.append({"ticker": ticker, "issuer": f"fictional-{symbol}", "eligible": True,
                         "from": _START.isoformat(), "known_at": calendar.isoformat()})
    prior = {}
    for i, day in enumerate(_weekdays()):
        start, end = datetime.combine(day, opening, zone), datetime.combine(day, closing, zone)
        sessions.append({
            **review, "date": day.isoformat(), "open": start.isoformat(), "close": end.isoformat(),
            "actions_reviewed_at": (end + timedelta(minutes=2)).isoformat(),
            "decision": (end + timedelta(minutes=5)).isoformat(),
        })
        received = (end + timedelta(minutes=1)).isoformat()
        for ticker, initial, cycle, amplitude, phase, padding in processes:
            wave = amplitude * sin(tau * i / cycle + phase)
            close = round(initial * (1 + .0006 * i + wave), 2)
            first = prior.get(ticker, close)
            prior[ticker] = close
            bars.append({
                "ticker": ticker, "issuer": "fictional-" + ticker.split(":")[1],
                "date": day.isoformat(), "received_at": received,
                "open": first, "high": round(max(first, close) * (1 + padding), 2),
                "low": round(min(first, close) * (1 - padding), 2), "close": close,
                "volume": 500000,
            })

    profile = {"synthetic": True, "exchange": exchange, "currency": currency, "unit_scale": scale,
               "lot_size": lot, "cost_bps": costs, "benchmark": benchmark, "timezone": timezone}
    evidence = {
        **profile, "version": 1, "source_id": f"demo-stops-{venue}-v1",
        "calendar_id": "fictional-weekdays-v1", "price_basis": "raw",
        "sessions": sessions, "listings": listings, "bars": bars,
        "actions": [], "filings": [], "sentiment": [],
    }
    with Path(output).open("x", encoding="utf-8", newline="\n") as file:
        json.dump(evidence, file, allow_nan=False, separators=(",", ":"))
        file.write("\n")
    return {
        **profile, "format": "stops", "market": venue, "evidence": str(output),
        "base": _BASE.isoformat(), "holdout_start": _HOLDOUT.isoformat(),
        "first_date": sessions[0]["date"], "first_signal": sessions[-(1 + 5 * _WINDOWS)]["date"],
        "as_of": sessions[-1]["date"], "windows": _WINDOWS, "selector": "full",
        "sessions": len(sessions), "rows": len(bars), "listings": len(listings),
    }
