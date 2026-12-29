"""Pre-signal open-to-close participation on a separate dated venue panel."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from .arithmetic import research_arithmetic
from .data import _valid_ohlc, _valid_volume
from .demo import is_demo
from .evidence import EvidenceMarket, _require
from .validation import _digest

_MINIMUM = 100
_HISTORY = 25
_RECENT = 5


def _windows(market, panel, indices):
    _require(isinstance(market, EvidenceMarket) and isinstance(panel, EvidenceMarket),
             "Use dated market and participation evidence")
    source, other = market.evidence._source, panel.evidence._source
    _require(all(source.profile[k] == other.profile[k] for k in ("exchange", "timezone", "currency", "calendar_id")),
             "Participation source differs from the order venue or calendar")
    for view in (market, panel):
        _require(view.sessions == tuple(day for day in view.evidence._source.calendar if day <= view.as_of),
                 "Changed participation calendar")
    _require(isinstance(indices, Iterable), "Supply scheduled participation indices")
    windows = {}
    previous = -1
    for i in indices:
        _require(type(i) is int and previous < i < len(market.sessions) and i >= _HISTORY,
                 "Use increasing signal indices with 25 preceding exchange sessions")
        previous = i
        end = bisect_left(panel.sessions, market.sessions[i])
        days = market.sessions[i - _HISTORY:i]
        _require(end >= _HISTORY and panel.sessions[end - _HISTORY:end] == days,
                 "Participation calendar must match all 25 prior sessions")
        windows[i] = days
    return windows


def _clocks(market, panel, day):
    a, b = (view.evidence._source.calendar[day] for view in (market, panel))
    _require((a.opening, a.close, a.decision, a.history_clocks()) ==
             (b.opening, b.close, b.decision, b.history_clocks()) and b.decision <= panel.evidence.cutoff
             and a.valid_at(a.decision) and b.valid_at(b.decision),
             "Participation decision unavailable or calendar clocks differ")
    return [str(day), a.opening.isoformat(), a.close.isoformat(), a.decision.isoformat(),
            a.review_terms(a.decision), b.review_terms(b.decision)]


def _originals(source, days):
    """Visit the raw input once, before the manifest can collapse duplicate symbols."""
    by_day = defaultdict(list)
    for row in source.observations:
        received, _, (bar, *_) = row
        if bar.date not in days or bar.exchange == "INDEX":
            continue
        session = source.calendar[bar.date]
        _require(type(received) is datetime and received.utcoffset() is not None and received >= session.close,
                 "Invalid participation receipt time")
        if received > session.decision:
            continue
        # Count only raw positive shares within the exact integer range used
        # by the panel. Validate even when this symbol later proves ambiguous.
        _require(bar.exchange == source.exchange and _valid_ohlc(bar)
                 and _valid_volume(bar.volume) and bar.volume < 2**53, "Invalid raw participation observation")
        by_day[bar.date].append(row)
    return by_day


def _measure(source, day, rows):
    decision = source.calendar[day].decision
    listings, quotes = defaultdict(list), defaultdict(list)
    for ticker, issuer, known, start, end, eligible, *_ in source.listings:
        if known <= decision and start <= day <= end:
            listings[ticker].append((issuer, known.isoformat(), str(start), str(end), eligible))
    for received, revision, (bar, issuer, _, withdrawn, *dispute) in rows:
        quotes[bar.key].append((issuer, received.isoformat(), revision, withdrawn,
                                bar.open, bar.high, bar.low, bar.close, bar.volume, *dispute))
    excluded = Counter()
    symbols = sorted(quotes.keys() | listings.keys())
    above = active = 0
    for key in symbols:
        owners, reports = listings[key], quotes[key]
        if len(reports) > 1:
            excluded["duplicate_symbol"] += 1
        elif len(owners) != 1 or not owners[0][-1]:
            excluded["listing_unavailable"] += 1
        elif not reports:
            excluded["missing_observation"] += 1
        else:
            issuer, _, revision, withdrawn, opening, _, _, close, shares, *dispute = reports[0]
            if issuer != owners[0][0] or revision or withdrawn or dispute:
                excluded["unresolved_observation"] += 1
            elif not shares:
                excluded["inactive_session"] += 1
            else:
                active += 1
                above += close > opening
    _require(active >= _MINIMUM, f"Participation requires 100 active symbols on {day}")
    return {"date": str(day), "decision_utc": decision.isoformat(), "population": len(symbols),
            "measured": active, "above_open": above, "excluded": dict(excluded),
            "universe_digest": _digest([(key, sorted(listings[key])) for key in symbols]),
            "observations_digest": _digest([(key, sorted(quotes[key])) for key in symbols])}


@research_arithmetic()
def participation(market: EvidenceMarket, panel: EvidenceMarket, indices: Iterable[int]) -> tuple[dict[int, Decimal], dict]:
    """Return one exact-date input per signal and a JSON-safe record of all contributing dates."""
    windows = _windows(market, panel, indices)
    source = panel.evidence._source
    required = {day for days in windows.values() for day in days}
    dates = sorted(required)
    clocks = [_clocks(market, panel, day) for day in dates]
    originals = _originals(source, required)
    observations = [_measure(source, day, originals[day]) for day in dates]
    rates = {day: Fraction(row["above_open"], row["measured"])
             for day, row in zip(dates, observations, strict=True)}
    values, signals = {}, []
    for i, days in windows.items():
        recent = sum(rates[d] for d in days[-_RECENT:]) / _RECENT
        prior = sum(rates[d] for d in days[:-_RECENT]) / (_HISTORY - _RECENT)
        gap = recent - prior
        scaled = max(-4, min(4, 10 * gap))
        values[i] = Decimal(scaled.numerator) / scaled.denominator
        signals.append({"signal_date": str(market.sessions[i]), "as_of": str(days[-1]), "from": str(days[0]),
                        "prior_pct": float(100 * prior), "recent_pct": float(100 * recent),
                        "gap_pp": float(100 * gap), "feature": float(scaled)})
    report = {
        "method": "prior-open-close-participation-v1", "exchange": source.exchange,
        "timezone": source.zone.key, "calendar_id": source.profile["calendar_id"],
        "source_id": source.profile["source_id"], "minimum_symbols": _MINIMUM,
        "synthetic": source.profile["synthetic"] or any(is_demo([r[2][0] for r in rows])
                                                      for rows in originals.values()),
        "signal_dates": len(windows), "covered_dates": len(dates), "observations": observations,
        "signals": signals, "calendar_digest": _digest(clocks),
        "universe_digest": _digest([(row["date"], row["universe_digest"]) for row in observations]),
        "verified_accuracy": False, "trading_authority": False,
    }
    return values, {**report, "digest": _digest(report)}
