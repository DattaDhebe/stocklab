"""Fictional daily prices for exercising the whole workflow without a data feed."""

import csv
import json
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from itertools import islice
from math import exp, sin, tau
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
# Fictional clocks, price units, lots and round-trip fee assumptions for illustration only.
_TERMS = {
    "us": ("America/New_York", time(9, 30), time(16), "USD", 1, 1, 12),
    "uk": ("Europe/London", time(8), time(16, 30), "GBP", .01, 1, 35),
    "japan": ("Asia/Tokyo", time(9), time(15), "JPY", 1, 100, 16),
    "india": ("Asia/Kolkata", time(9, 15), time(15, 30), "INR", 1, 1, 22),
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
# Two expensive lots and four smaller alternatives for the preselection example.
_SLOT_SERIES = (
    ("SPL_PEAK", 900000, .0014, .018, .2, .005, 250000),
    ("SPL_RIDGE", 850000, .0016, .030, .1, .006, 360000),
    ("SPL_GLASS", 18, .0015, .025, .4, .007, 280000),
    ("SPL_PINE", 22, .0012, .018, .1, .006, 620000),
    ("SPL_CLAY", 25, .0014, .021, .3, .004, 490000),
    ("SPL_IRON", 29, .0016, .016, .6, .007, 750000),
)
_END = date(2025, 12, 31)
_DAYS = [d for d in (_END - timedelta(days=i) for i in reversed(range(630))) if d.weekday() < 5]
# More than two earlier years give the order example a separate sale history.
_PAIRED_DAYS = [d for d in (_END - timedelta(days=i) for i in reversed(range(1120))) if d.weekday() < 5]
_BONUS_SIGNAL = _DAYS.index(date(2025, 8, 20))
_BONUS_NAMES = ("SPL_CREST", "SPL_MESA", "SPL_SUMMIT", "SPL_BONUS")


def _generate(market: str, series=_SERIES, *, days=_DAYS) -> Iterator[Bar]:
    venue, seed = _PROFILES[market]
    index = DEMO_MARKETS[market].split(":")[1]
    rng = Random(seed)
    previous = {}
    shocks = {}
    for i, day in enumerate(days):
        common_move = rng.uniform(-0.006, 0.006)
        for symbol, base, drift, amplitude, phase, noise, volume in series:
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


def _bonus_bars(market):
    """Three unaffordable lots and a fourth listing quoted in new units on the ex-date."""
    venue = _PROFILES[market][0]
    scale, lot = _TERMS[market][4:6]
    for i, benchmark in enumerate(_generate(market, _SERIES[:1])):
        yield benchmark
        # Small alternating moves give each listing a measurable trend.
        offset = i - _BONUS_SIGNAL
        for name, price in zip(_BONUS_NAMES, (50000, 60000, 70000, 30 if lot == 100 else 100), strict=True):
            factor = 2 if name == "SPL_BONUS" and offset >= 2 else 1
            unit = price / (scale * factor)
            opening = unit * (1 + .002 * ((offset - 1) // 2))
            closing = unit * (1 + .002 * (offset // 2))
            prices = [round(x, 5) for x in (opening, closing * 1.002, opening * .998, closing)]
            yield Bar(benchmark.date, venue, name, *prices, 1_000_000)


_MARKERS = {s for s, *_ in _SERIES + _SLOT_SERIES if s and s.startswith("SPL_")} | set(_BONUS_NAMES)
# ALPHA and NIFTY50 alone are ambiguous. Compare actual early rows for these slices.
_SIGNATURES = {bar for name in DEMO_MARKETS for bar in islice(_generate(name), len(_SERIES) * 5)}


def participation_panel(market, size=100, *, include=None):
    """Build a separate v1 panel on the exact venue calendar, without changing the stock book."""
    source = market.evidence._source
    sessions, bars, listings = [], [], []
    for number in range(size):
        listings.append({"ticker": f"{market.exchange}:P{number:04}", "issuer": f"ISSUE{number}",
                         "from": str(market.sessions[0]), "eligible": True,
                         "known_at": source.calendar[market.sessions[0]].opening.isoformat()})
    for i, day in enumerate(market.sessions):
        s = source.calendar[day]
        session = {"date": str(day), "open": s.opening.isoformat(), "close": s.close.isoformat(),
                   "decision": (s.configured_decision or s.decision).isoformat(),
                   "actions_reviewed_at": s.close.isoformat()}
        if s.history_ready_at:
            session["history_ready_at"] = s.history_ready_at.isoformat()
        sessions.append(session)
        if include is not None and day not in include:
            continue
        for number, listing in enumerate(listings):
            bars.append({"date": str(day), "ticker": listing["ticker"], "issuer": listing["issuer"],
                         "open": 100, "high": 102, "low": 98, "close": 101 if number < (25 + i % 30) else 99,
                         "received_at": session["close"], "volume": 1000})
    return {**{key: source.profile[key] for key in ("exchange", "timezone", "calendar_id", "currency")},
            "version": 1, "price_basis": "raw", "source_id": "practice-participation", "synthetic": True,
            "lot_size": 1, "unit_scale": 1, "sessions": sessions, "listings": listings, "bars": bars}


def is_demo(bars: list[Bar]) -> bool:
    """Flag demo symbols or exact early demo bars, including in mixed data."""
    return any(bar.symbol in _MARKERS or bar in _SIGNATURES for bar in bars)


def write_demo(output: Path, market: str = "india") -> dict:
    """Write 90 weekday weeks, ignoring exchange holidays, to a new file."""
    from .study import _outside_forecast_book

    if market not in DEMO_MARKETS:
        raise ValueError(f"unknown demo market, choose from {', '.join(DEMO_MARKETS)}")
    _outside_forecast_book(output)
    with Path(output).open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("date", "exchange", "symbol", "open", "high", "low", "close", "volume"))
        for b in _generate(market):
            prices = [f"{x:.2f}" for x in (b.open, b.high, b.low, b.close)]
            writer.writerow([b.date, b.exchange, b.symbol, *prices, b.volume])

    return _summary(output, market)


def write_date_demo(output: Path, market: str) -> dict:
    """Use scripted confirmation votes to illustrate a date comparison without a fit."""
    from .economics import _terms
    from .evidence import load_evidence
    from .horizon_funding import FundingOptions, compare_accounts
    from .order_dashboard import write_order_dashboard
    from .research import protection_levels
    from .study import _outside_forecast_book

    # Bit zero confirms the first offer and bit one confirms the second.
    # These votes and forecasts never depend on subsequent market data.
    votes = (0, 2, 3, 1, 0, 2, 1, 3)
    estimates = (.05, .03, .04, .06, .07, .04, .03, .05)
    _outside_forecast_book(output)
    folder = Path(output)
    folder.mkdir(mode=0o700)
    evidence, dashboard = folder / "demo.evidence.json", folder / "dates.html"
    demo = write_evidence_demo(evidence, market, stop_fills=True)
    panel = load_evidence(evidence, date.fromisoformat(demo["last_date"])).market(selector="full")
    first = len(panel.sessions) - 91 - (len(votes) - 1) * 5
    offers, decisions = {}, []
    for j, mask in enumerate(votes):
        i = first + j * 5
        view = panel.at(i).market(selector="full")
        watch = [r for r in view.candidates(i) if r["status"] == "WATCH"]
        rows = []
        for rank, row in enumerate(watch[:2], 1):
            bars = view.signal_series(i)[row["ticker"]]
            levels = protection_levels([bars[d] for d in view.sessions[-15:]], 3)
            confirmed = bool(mask & (1 << (rank - 1)))
            rows.append(dict(row, rank=rank, original="kept", score="kept" if confirmed else "below_prior",
                             expected_gross=estimates[j], levels=levels))
        offers[i] = rows
        decisions.append({"day": str(view.as_of), "expected_gross": estimates[j],
                          "offers": [{"ticker": r["ticker"], "confirmed": r["score"] == "kept"} for r in rows]})
    terms = {key: _terms(panel, None, 100000, m) for m, key in enumerate(("normal", "doubled"), 1)}
    lengths = {"swing": 15, "positional": 90}
    funded = compare_accounts(panel, tuple(offers), dict.fromkeys(lengths, offers), lengths, terms, 100000,
                              FundingOptions(date_controls=True), 0, set(), order_review=True)
    write_order_dashboard({"context": panel.context(), "funded": funded, "kind": "scripted_date_demo"}, dashboard)
    return {"synthetic": True, "model_trained": False, "verified_accuracy": False, "trading_authority": False,
            "notice": "Fictional market and scripted votes. No learned forecasts or real performance.",
            "evidence": str(evidence), "dashboard": str(dashboard), "currency": funded["currency"],
            "comparison_id": funded["comparison_id"], "decisions": decisions,
            "cases": [{k: row[k] for k in ("horizon", "costs", "date_controls")} for row in funded["scenarios"]]}


def _summary(output, market):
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


def _entry_demo(evidence):
    before, signal, entry = evidence["sessions"][-3:]
    calendar_end = (datetime.fromisoformat(entry["decision"]) + timedelta(minutes=25)).isoformat()
    for session in (before, signal, entry):
        session.update(calendar_known_at=before["open"], calendar_expires_at=calendar_end)
    # Fictional quote support changes on a single dated session.
    entry.update(quote_open=(datetime.fromisoformat(entry["open"]) + timedelta(minutes=10)).isoformat(),
                 quote_close=(datetime.fromisoformat(entry["close"]) - timedelta(minutes=15)).isoformat())
    reviews = evidence["entry_reviews"] = []
    for listing in evidence["listings"]:
        identity = {k: listing[k] for k in ("issuer", "ticker")}
        symbol = identity["ticker"].split(":")[1]
        if symbol == "SPL_WAVE":
            evidence["actions"].append({**identity, "kind": "dividend", "amount": 1,
                                        "known_at": signal["decision"], "ex_date": entry["date"]})
        if symbol == "SPL_THIN":
            continue
        for origin, target in ((before, signal), (signal, entry)):
            expiry = origin["decision"] if symbol == "SPL_FLAT" and target is entry else target["close"]
            reviews.append({**identity, "from": target["date"], "through": target["date"], "complete": True,
                            "received_at": origin["close"], "reviewed_at": origin["actions_reviewed_at"],
                            "expires_at": expiry, "source_expires_at": target["decision"],
                            "basis_expires_at": target["decision"]})
    return {"format": "entry-review", "as_of": signal["date"], "entry_date": entry["date"]}


def write_evidence_demo(output: Path, market: str, *, interrupted=False, market_filter=False, slot_study=False,
                        bonus_replay=False, entry_review=False, paired=False, stop_fills=False) -> dict:
    """Wrap the same raw demo panel in a fictional receipt and disclosure history."""
    from .study import _outside_forecast_book

    if market not in DEMO_MARKETS:
        raise ValueError(f"unknown demo market, choose from {', '.join(DEMO_MARKETS)}")
    _outside_forecast_book(output)
    timezone, opening, closing, currency, scale, lot, costs = _TERMS[market]
    try:
        zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError:
        raise ValueError("Missing time zone database. Install tzdata.") from None
    venue = _PROFILES[market][0]
    sessions, bars, listings, filings, sentiment = [], [], [], [], []
    receipts = {}
    # Two predetermined shocks apply to every stock, independent of rank or
    # any later simulated fill. The fictional index follows its original path.
    stop_sessions = {"intraday": "2025-07-11", "opening_gap": "2025-08-08"} if stop_fills else {}
    paired = paired or stop_fills
    days = _PAIRED_DAYS if paired else _DAYS
    for day in days:
        start = datetime.combine(day, opening, zone)
        end = datetime.combine(day, closing, zone)
        if day == date(2025, 12, 24):
            end = start + timedelta(hours=3)
        receipts[day] = (end + timedelta(minutes=1)).isoformat()
        sessions.append({
            "date": day.isoformat(), "open": start.isoformat(), "close": end.isoformat(),
            "actions_reviewed_at": (end + timedelta(minutes=2)).isoformat(),
            "decision": (end + timedelta(minutes=5)).isoformat(),
        })
    panel = _bonus_bars(market) if bonus_replay else _generate(market, _SERIES + _SLOT_SERIES if slot_study else _SERIES)
    if paired:
        # Same seeded generator, with different phases to give the two rankings
        # meaningful choices. Scale fictional prices to keep a whole lot affordable.
        series = [_SERIES[0]]
        symbols = ("SPL_GLASS", "SPL_PINE", "SPL_CLAY", "SPL_IRON", "SPL_DRIFT", "SPL_WAVE", "SPL_TURN", "SPL_FLAT")
        for j, symbol in enumerate(symbols):
            series.append((symbol, (12 + j) / scale, .0013, .032, j * .8, .006 + .001 * j, 800000))
        panel = _generate(market, series, days=days)
    for bar in panel:
        if interrupted and bar.symbol == "ALPHA" and bar.date == _DAYS[-11]:
            continue
        identity = {"ticker": bar.key, "issuer": f"demo-{market}-{bar.symbol}"}
        bars.append({
            **identity, "date": bar.date.isoformat(), "received_at": receipts[bar.date],
            "open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close,
            "volume": bar.volume,
        })
        if stop_sessions and bar.exchange != "INDEX":
            row = bars[-1]
            if row["date"] == stop_sessions["intraday"]:
                row["low"] = round(bar.low * .85, 4)
            elif row["date"] == stop_sessions["opening_gap"]:
                row.update(open=round(bar.open * .88, 4), low=round(bar.low * .83, 4))
        if bar.date != days[0] or bar.exchange == "INDEX":
            continue
        i = len(listings)
        listings.append({
            **identity, "from": sessions[0]["date"], "known_at": sessions[0]["open"],
            "eligible": True, "sector": ("utilities", "materials", "technology")[i % 3],
        })
        for year in (2024, 2025):
            published = datetime(year, 10, 10, 10, tzinfo=zone)
            filings.append({
                **identity, "period": "quarter", "period_end": f"{year}-09-30",
                "scope": "group", "currency": currency, "basis": "demo",
                "published_at": published.isoformat(),
                "received_at": (published + timedelta(minutes=5)).isoformat(),
                "reviewed_at": (published + timedelta(days=1)).isoformat(),
                "revenue": 1000 + 80 * i + (year - 2024) * (120 - 30 * i),
                "net_profit": 90 - 15 * i + (year - 2024) * 8,
                "operating_cash_flow": 120 - 12 * i, "total_debt": 200 + 20 * i,
                "cash_and_equivalents": 60 + 4 * i, "total_equity": 500 + 10 * i,
            })
        for index, score in ((-7, .35), (-3, -.15)):
            sentiment.append({
                **identity, "id": f"event-{i}-{abs(index)}",
                "published_at": sessions[index]["close"],
                "received_at": sessions[index + 1]["open"], "score": score * (-1)**i,
            })
    evidence = {
        "version": 1, "source_id": f"demo-{market}-v1", "synthetic": True,
        "exchange": venue, "timezone": timezone, "calendar_id": "fictional-weekdays-v1",
        "currency": currency, "unit_scale": scale, "lot_size": lot, "cost_bps": costs,
        "price_basis": "raw", "benchmark": DEMO_MARKETS[market],
        "sessions": sessions, "listings": listings, "bars": bars, "actions": [],
        "filings": filings, "sentiment": sentiment,
    }
    entry_info = _entry_demo(evidence) if entry_review else {}
    bonus = {}
    if bonus_replay:
        entry, ex = sessions[_BONUS_SIGNAL + 1:_BONUS_SIGNAL + 3]
        listing = next(item for item in listings if item["ticker"] == venue + ":SPL_BONUS")
        evidence["actions"].append({
            "ticker": listing["ticker"], "issuer": listing["issuer"], "kind": "bonus",
            "numerator": 1, "denominator": 1, "ex_date": ex["date"], "known_at": entry["decision"],
        })
        bonus = {"bonus_ticker": listing["ticker"], "entry_date": entry["date"], "ex_date": ex["date"]}
    if market_filter:
        # A temporary decline and one late publication on separate dates
        # exercise both vetoes without changing the original price panel.
        evidence["market_index"] = "INDEX:DEMO_BROAD"
        for i, session in enumerate(sessions):
            price = 900 + .6 * i - (21 if i in (len(sessions) - 95, len(sessions) - 94) else 0)
            stamp = sessions[i + 1]["open"] if i == len(sessions) - 93 else receipts[_DAYS[i]]
            bars.append({"ticker": evidence["market_index"], "issuer": "demo-broad",
                         "date": session["date"], "received_at": stamp, "open": price,
                         "high": price + 1, "low": price - 1, "close": price, "volume": 0})
    with Path(output).open("x", encoding="utf-8", newline="\n") as file:
        json.dump(evidence, file, indent=2, allow_nan=False)
        file.write("\n")
    return {**_summary(output, market), "format": "evidence", "currency": currency,
            "listings": len(listings), "rows": len(bars), "sessions": len(days),
            **({"stop_sessions": stop_sessions} if stop_sessions else {}),
            "first_date": str(days[0]), **bonus, **entry_info,
            **({"gap_date": _DAYS[-11].isoformat()} if interrupted else {}),
            "unit_scale": scale, "lot_size": lot, "cost_bps": costs}
