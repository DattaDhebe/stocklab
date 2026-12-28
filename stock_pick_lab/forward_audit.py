"""Read-only daily receipt coverage for a frozen, five-session selection."""

import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .arithmetic import checked_float
from .data import Bar, _valid_ohlc, _valid_volume
from .economics import HORIZON
from .evidence import (
    Evidence,
    _clock,
    _day,
    _latest_price,
    _Manifest,
    _require,
    _revision,
    _unique,
    _validate_structure,
)

_BAD_NUMBER = object()


def _audit_float(text):
    # Defer this one error until the surrounding field is known. Never
    # substitute a rounded value or a usable zero in the evidence.
    try:
        return checked_float(text)
    except ValueError:
        return _BAD_NUMBER


def _audit_fields(pairs):
    for field, value in pairs:
        if value is _BAD_NUMBER and field not in ("open", "high", "low", "close", "volume"):
            raise ValueError("Number loses precision outside a daily bar")
    return _unique(pairs)


def _inspect(data, as_of, snapshot, selector, min_turnover):
    """Isolate bad numeric reports. Never expose this projection to a grader."""
    from .snapshot import _verified_snapshot

    _validate_structure(data)
    clean, rejected = [], []
    for row in data["bars"]:
        day = _day(row["date"])
        bar = Bar(day, *row["ticker"].split(":"), *(row.get(k) for k in ("open", "high", "low", "close", "volume")))
        issues = []
        if not _valid_ohlc(bar):
            issues.append("invalid_ohlc")
        if not _valid_volume(bar.volume):
            issues.append("invalid_volume")
        if issues:
            rejected.append((day, row, issues))
        else:
            clean.append(row)
    source = _Manifest({**data, "bars": clean})
    market = Evidence(source, as_of, None).market(min_turnover, selector=selector)
    saved = _verified_snapshot(market, snapshot)
    signal = _day(saved["cutoff"])
    problems = defaultdict(set)
    for day, row, reasons in rejected:
        key, _ = source._key(row, allow_index=True)
        when = _clock(row["received_at"])
        _require(when >= source.calendar[day].close, "Bar received before session close")
        _revision(row)
        _require(type(row.get("withdrawn", False)) is bool, "Invalid withdrawal flag")
        if when <= market.evidence.cutoff:
            _require(day > signal, "Invalid observation in original history")
            problems[key, day].update(reasons)
    return session_audit(market, saved, problems)


def audit_forward(evidence: Path, snapshot: Path, as_of: date, *, selector="legacy", min_turnover=0.0) -> dict:
    """Check dated receipts without accepting, exporting or grading a repaired dataset."""
    try:
        data = json.loads(Path(evidence).read_text(encoding="utf-8-sig"),
                          object_pairs_hook=_audit_fields, parse_float=_audit_float)
        return _inspect(data, as_of, snapshot, selector, min_turnover)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid evidence fields or date outside the supplied calendar") from None


def _receipt(claims, issuer, available, problems):
    if problems:
        return "invalid", sorted(problems), None
    if not claims:
        return "missing", ["missing_session"], None
    if any(terms[1] != issuer for _, _, terms in claims):
        return "conflict", ["issuer_conflict"], None
    resolved = _latest_price(claims)
    if resolved is None:
        return "conflict", ["price_conflict"], None
    received, (_, _, _, withdrawn), _ = resolved
    if withdrawn:
        return "withdrawn", ["price_withdrawn"], None
    if not available:
        return "conflict", ["listing_unavailable"], None
    return "observed", [], received.isoformat()


def session_audit(market, saved, problems=None):
    """Read visible claims once. A short calendar never implies a missing weekday."""
    from .snapshot import _capture_timing

    signal = _day(saved["cutoff"])
    calendar = market.evidence._source.calendar
    future = [d for d in calendar if d > signal][:HORIZON]
    mature = [day for day in future if calendar[day].decision <= market.evidence.cutoff]
    view = market._outcome_market(mature[-1]) if mature else market
    groups = defaultdict(list)
    selected = {r["ticker"]: r["issuer"] for r in saved["choices"]["choices"]}
    keys = set(selected) | {market.benchmark}
    for row in view.evidence._observations:
        bar = row[2][0]
        if bar.key in keys and bar.date in mature:
            groups[bar.key, bar.date].append(row)

    def review(ticker, issuer):
        rows = []
        for i in range(HORIZON):
            day = future[i] if i < len(future) else None
            if day is None or day not in mature:
                status, reasons, received = ("unscheduled" if day is None else "future"), [], None
            else:
                status, reasons, received = _receipt(
                    groups[ticker, day], issuer, day in view.series.get(ticker, {}),
                    problems.get((ticker, day)) if problems else None)
            rows.append({"session": i + 1, "date": str(day) if day else None, "status": status,
                         "received_at": received, "reasons": reasons})
        counts = Counter(row["status"] for row in rows)
        return {"ticker": ticker, "issuer": issuer, "sessions": rows, "counts": dict(counts),
                "complete": counts["observed"] == HORIZON}

    picks = [review(key, selected[key]) for key in saved["selected"]]
    benchmark = None
    if market.benchmark:
        # Keep the index identity at the signal, even after an index symbol is reused.
        original = market.at(market.sessions.index(signal))
        issuers = {terms[1] for _, _, terms in original._observations if terms[0].key == market.benchmark}
        benchmark = review(market.benchmark, next(iter(issuers)) if len(issuers) == 1 else None)
    counts = Counter()
    for pick in picks:
        counts.update(pick["counts"])
    return {
        "kind": "forward_receipt_audit", "exchange": market.exchange, "as_of": str(market.as_of),
        "data_kind": "synthetic_or_mixed" if market.synthetic else "user_supplied_unverified",
        "signal_date": str(signal), "cutoff_utc": market.evidence.cutoff.isoformat(),
        "capture_timing": _capture_timing(market, saved), "selected": saved["selected"], "picks": picks,
        "counts": dict(counts), "benchmark": benchmark,
        "complete": bool(picks) and all(p["complete"] for p in picks) and (not benchmark or benchmark["complete"]),
        "verified_forward": False, "verified_accuracy": False, "trading_authority": False,
        "warnings": ["Coverage checks daily receipts only. It cannot establish a fill, return or valid forecast.",
                     "Calendar, issuer and receipt times are supplied locally and unverified."],
    }
