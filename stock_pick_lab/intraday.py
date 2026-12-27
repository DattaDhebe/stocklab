"""Reconstruct a recorded five-minute setup from a single declared trading segment."""

import re
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .data import _identity
from .demo import _PROFILES, _TERMS
from .evidence import _clock, _label, _require

_HEADER = {"format", "synthetic", "ticker", "issuer", "currency", "timezone", "segment_start",
           "segment_end", "signal_end", "decision_utc", "attempt_utc", "minimum_turnover",
           "reward_multiple", "record", "minutes"}
_PRICES = ("open", "high", "low", "close")
_MINUTE_FIELDS = {"ticker", "issuer", "start", "received_at", "volume", *_PRICES}
_RECORD_FIELDS = {"attempted", "label", "stop", "target"}
_MINUTE = timedelta(minutes=1)
_COUNT = 105
_SCALE = 10**8


class _Bar(NamedTuple):
    open: int
    high: int
    low: int
    close: int
    volume: int


def _ticks(value, low=1e-8, high=10**12):
    _require(type(value) in (int, float) and low <= value <= high, "Invalid quote or turnover")
    units = Fraction(str(value)) * _SCALE
    _require(units.denominator == 1, "Supply at most eight decimal places")
    return units.numerator


def _zone(name):
    _require(isinstance(name, str) and re.fullmatch(r"[\w+-]+(?:/[\w+-]+)*", name, re.ASCII)
             and name not in {"localtime", "posixrules"}, "Expected an IANA timezone")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None


def _boundary(text, zone):
    instant = _clock(text, zone=zone)
    _require(not instant.second and not instant.microsecond, "Expected a whole-minute boundary")
    return instant


def _utc(text):
    _require(isinstance(text, str) and text.endswith(("Z", "+00:00")), "Expected an explicit UTC time")
    return _clock(text)


def _block(rows):
    _require(rows[0].volume and rows[-1].volume, "Missing volume at a five-minute endpoint")
    traded = [r for r in rows if r.volume]
    high, low = max(r.high for r in rows), min(r.low for r in rows)
    _require(high == max(r.high for r in traded) and low == min(r.low for r in traded),
             "Five-minute extreme lacks reported volume")
    return _Bar(rows[0].open, high, low, rows[-1].close, sum(r.volume for r in rows))


def _history(data, zone, signal, decision, attempt):
    start, end = (_boundary(data[k], zone) for k in ("segment_start", "segment_end"))
    first = signal - _COUNT * _MINUTE
    _require(start <= first and signal <= decision < attempt < end and attempt >= signal + 5 * _MINUTE,
             "Invalid trading segment, decision clock or attempt time")
    _require((first - start) % (5 * _MINUTE) == timedelta(0),
             "Signal window must align with the segment's five-minute grid")
    minutes = data["minutes"]
    _require(isinstance(minutes, list) and _COUNT <= len(minutes) <= 10000, "Supply 105 to 10000 minutes")
    seen, window = set(), {}
    for row in minutes:
        _require(isinstance(row, dict) and row.keys() == _MINUTE_FIELDS
                 and row["ticker"] == data["ticker"] and row["issuer"] == data["issuer"],
                 "Unexpected minute fields or listing identity")
        when = _boundary(row["start"], zone)
        receipt = _clock(row["received_at"])
        _require(when not in seen and start <= when < end and when + _MINUTE <= receipt <= attempt,
                 "Duplicate, out-of-segment, future or premature minute record")
        seen.add(when)
        volume = row["volume"]
        _require(type(volume) is int and 0 <= volume < 10**18, "Expected whole share volume")
        bar = _Bar(*(_ticks(row[k]) for k in _PRICES), volume)
        _require(bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high,
                 "Invalid minute price range")
        if first <= when < signal:
            _require(receipt <= decision, "A setup minute arrived after the recorded decision")
            window[when] = bar
    # Unique whole-minute starts inside this half-open interval prove contiguity.
    _require(len(window) == _COUNT, "Gap in the 105-minute setup history")
    ordered = [window[t] for t in sorted(window)]
    return [_block(ordered[i:i + 5]) for i in range(0, _COUNT, 5)]


def _pattern(prior, bar, mean):
    if bar.low < min(b.low for b in prior) and bar.close > max(prior[-1].high, bar.open):
        return "reversal"
    if bar.close > max(b.high for b in prior):
        return "breakout"
    if prior[-2].close < prior[-1].close < bar.close and bar.close > mean:
        return "momentum"
    return None


def _within_stop_limit(close, distance):
    return 10 * distance <= close


def _setup(bars, minimum, reward):
    prior, bar = bars[:-1], bars[-1]
    volume = sum(b.volume for b in prior)
    _require(volume > 0, "Prior volume must be positive")
    relative = Fraction(bar.volume * len(prior), volume)
    turnover = bar.close * bar.volume
    mean = Fraction(sum(b.close for b in prior), len(prior))
    ranges = [max(b.high, a.close) - min(b.low, a.close)
              for a, b in zip(bars[-15:-1], bars[-14:], strict=True)]
    atr = Fraction(sum(ranges), 14)
    distance = max(2 * atr, bar.close - min(b.low for b in bars[-5:]) + atr / 4)
    # The simulated order uses the recorded stop. Rounding down by a
    # fraction of a tick must not take its loss beyond the original limit.
    stop = round(bar.close - distance)
    pattern = _pattern(prior, bar, mean)
    checks = {
        "relative_volume": relative >= 1, "turnover": turnover >= minimum,
        "signal_range": bar.high > bar.low, "atr_risk": 0 < 30 * atr <= bar.close,
        "extended": bar.close <= mean + 3 * atr,
        "stop_risk": _within_stop_limit(bar.close, max(distance, bar.close - stop)),
        "no_pattern": pattern is not None,
    }
    reasons = [name for name, passed in checks.items() if not passed]
    metrics = {
        "signal_close": bar.close / _SCALE, "signal_volume": bar.volume, "prior_volume": volume,
        "relative_volume": float(relative), "turnover": turnover / _SCALE,
        "prior_mean_close": float(mean / _SCALE), "atr_14": float(atr / _SCALE),
        "stop_distance": float(distance / _SCALE),
    }
    if reasons:
        return None, None, None, reasons, metrics
    # Keep the target independent of the rounded stop.
    target = round(bar.close + reward * distance)
    _require(0 < stop < bar.close < target, "Insufficient quote precision for distinct recorded levels")
    return pattern, stop, target, reasons, metrics


def _audit(data):
    _require(isinstance(data, dict) and data.keys() == _HEADER and type(data["format"]) is int
             and data["format"] == 1 and type(data["synthetic"]) is bool, "Expected a version 1 minute audit")
    venue, symbol = _identity(*data["ticker"].split(":"))
    _require(venue != "INDEX" and data["ticker"] == f"{venue}:{symbol}"
             and re.fullmatch("[A-Z]{3}", data["currency"]), "Invalid listing or currency")
    _label(data["issuer"])
    reward = data["reward_multiple"]
    _require(type(reward) is int and reward in (1, 2), "Supply reward multiple 1 or 2")
    minimum = _ticks(data["minimum_turnover"], 0, 5 * 10**30)
    zone = _zone(data["timezone"])
    signal = _boundary(data["signal_end"], zone)
    decision, attempt = _utc(data["decision_utc"]), _utc(data["attempt_utc"])
    bars = _history(data, zone, signal, decision, attempt)
    label, stop, target, reasons, metrics = _setup(bars, minimum, reward)
    record = data["record"]
    _require(isinstance(record, dict) and record.keys() == _RECORD_FIELDS
             and type(record["attempted"]) is bool, "Supply the original attempt or refusal record")
    _require(not record["attempted"] or label is not None, "Attempt without a qualifying setup")
    _require(record["label"] == label, "Recorded label differs from the reconstructed setup")
    for name, expected in (("stop", stop), ("target", target)):
        actual = record[name]
        _require((actual is None if expected is None else _ticks(actual, high=2 * 10**12) == expected),
                 f"Recorded {name} differs from the reconstructed setup")
    return {
        "format": 1, "kind": "intraday_setup_audit", "matched": True, "eligible": label is not None,
        **{k: data[k] for k in ("synthetic", "ticker", "issuer", "currency", "timezone",
                                "minimum_turnover", "reward_multiple")},
        "signal_end": signal.isoformat(), "decision_utc": decision.isoformat(), "attempt_utc": attempt.isoformat(),
        "minutes_used": _COUNT, "minutes_excluded": len(data["minutes"]) - _COUNT,
        "metrics": metrics, "reasons": reasons, **record,
        "verified_accuracy": False, "verified_execution": False, "trading_authority": False,
        "limitations": "The supplied segment, prints and timestamps are unverified. "
                       "A match establishes no fill, profit or predictive accuracy.",
    }


def audit_intraday(data: dict) -> dict:
    """Check one recorded setup without changing it or inferring a trading session."""
    try:
        return _audit(data)
    except (TypeError, AttributeError, OverflowError):
        raise ValueError("Invalid minute audit field or clock") from None


def demo_intraday(venue: str) -> dict:
    """Generate a fictional uninterrupted two-hour segment and one matching record."""
    _require(isinstance(venue, str) and venue in _TERMS, "Choose us, uk, japan or india")
    name, opening, _, currency, *_ = _TERMS[venue]
    zone = _zone(name)
    start = datetime(2025, 1, 8, opening.hour, opening.minute, tzinfo=zone)
    signal = start + _COUNT * _MINUTE
    identity = {"ticker": f"{_PROFILES[venue][0]}:SPL_MINUTE", "issuer": "fictional-minute"}
    minutes = []
    for i in range(_COUNT):
        when = start + i * _MINUTE
        high, low, close = (102, 100, 102) if i >= 100 else (101, 99, 100)
        minutes.append({**identity, "start": when.isoformat(), "open": 100, "high": high,
                        "low": low, "close": close, "volume": 100,
                        "received_at": (when + _MINUTE + timedelta(seconds=1)).isoformat()})
    return {
        "format": 1, "synthetic": True, **identity, "currency": currency, "timezone": name,
        "segment_start": start.isoformat(), "segment_end": (start + 120 * _MINUTE).isoformat(),
        "signal_end": signal.isoformat(), "decision_utc": (signal + timedelta(seconds=10)).astimezone(UTC).isoformat(),
        "attempt_utc": (signal + 5 * _MINUTE).astimezone(UTC).isoformat(),
        "minimum_turnover": 50000, "reward_multiple": 2, "minutes": minutes,
        "record": {"attempted": True, "label": "breakout", "stop": 98, "target": 110},
    }
