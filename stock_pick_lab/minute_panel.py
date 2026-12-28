"""Build a common intraday opportunity grid from local, offset-aware minute records."""

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from fractions import Fraction
from functools import lru_cache
from typing import NamedTuple

from .data import _identity
from .demo import _PROFILES, _TERMS
from .evidence import _day, _label, _lot, _on_local_day, _require
from .intraday import _COUNT, _MINUTE, _Bar, _block, _boundary, _setup, _ticks, _zone

_FIELDS = {"format", "exchange", "currency", "timezone", "synthetic", "capital", "cost_bps",
           "fixed_fee", "minimum_turnover", "reward_multiple", "test_start", "listings", "sessions"}
_HISTORY = 240
_MINUTE_US = 60_000_000
_DECISION_US = 10_000_000
_MAX_ROWS = 2_500_000
_DEMO_LABELS = "ABC"


class Minute(NamedTuple):
    bar: _Bar
    open_us: int | None
    close_us: int


class Candidate(NamedTuple):
    ticker: str
    signal: int
    pattern: str
    close: int
    stop: int
    target: int
    turnover: int
    score: Fraction


@dataclass(frozen=True, slots=True)
class Session:
    date: str
    start: datetime
    end: datetime
    rows: dict[str, tuple[Minute, ...]]
    signals: dict[int, list[Candidate]]
    excluded: dict[str, int]


class _Source(NamedTuple):
    grid: dict
    common: tuple[str, ...]
    eligible: tuple[str, ...]
    issuers: dict[str, str]
    lots: dict[str, int]
    minimum: int
    reward: int


@dataclass(frozen=True, slots=True)
class Panel:
    exchange: str
    currency: str
    timezone: str
    synthetic: bool
    capital: int
    cost_bps: int
    fixed_fee: int
    test_start: str
    lots: dict[str, int]
    issuers: dict[str, str]
    sessions: list[Session]
    coverage: dict
    latest_receipt: datetime
    _source: _Source = field(repr=False, compare=False)

    def individual(self, ticker: str, *, matched: bool) -> "Panel":
        """Use shared dates for a pool member or the supplied dates of one listing."""
        source = self._source
        _require(type(matched) is bool and type(ticker) is str and ticker in source.lots,
                 "Choose a supplied ticker and an explicit date basis")
        observed = [day for day, (_, _, rows) in source.grid.items() if ticker in rows]
        prior = sum(day < self.test_start for day in observed)
        if matched:
            _require(ticker in source.eligible, "Matched controls require a frozen pool member")
            dates = source.common
        else:
            _require(20 <= prior < len(observed), "Require 20 training sessions and at least one test session")
            dates = observed
        train = sum(day < self.test_start for day in dates)
        issuer = source.issuers[ticker]
        coverage = {
            "listings": {ticker: {"issuer": issuer, "training_sessions": prior,
                                  "test_sessions": len(observed) - prior, "eligible": True, "reason": None}},
            "eligible": [ticker], "excluded": [], "supplied_sessions": len(source.grid),
            "training_sessions": train, "test_sessions": len(dates) - train,
            "excluded_dates": sorted(source.grid.keys() - set(dates)),
            "basis": "matched" if matched else "own", "pool_member": ticker in source.eligible,
        }
        return replace(self, lots={ticker: source.lots[ticker]}, issuers={ticker: issuer}, coverage=coverage,
                       sessions=_build(source, dates, [ticker]))


def _listings(data):
    venue = data["exchange"]
    _require(venue != "INDEX" and _identity(venue, "X")[0] == venue, "Expected an uppercase stock exchange")
    listings = data["listings"]
    _require(type(listings) is list and 1 <= len(listings) <= 100, "Supply 1 to 100 listings")
    issuers, lots = {}, {}
    for item in listings:
        _require(type(item) is dict and item.keys() == {"ticker", "issuer", "lot_size"},
                 "Expected ticker, issuer and lot size")
        ticker = item["ticker"]
        exchange, symbol = _identity(*ticker.split(":"))
        issuer = _label(item["issuer"])
        _require(exchange == venue and ticker == f"{exchange}:{symbol}"
                 and ticker not in issuers and issuer not in issuers.values(),
                 "Require one stable issuer per distinct listing on the declared exchange")
        issuers[ticker], lots[ticker] = issuer, _lot(item["lot_size"])
    return issuers, lots


def _opening_delay(volume, open_us):
    _require(open_us is None if not volume else type(open_us) is int and 0 <= open_us < _MINUTE_US,
             "Invalid opening receipt delay")


def _closing_delay(close_us):
    # timedelta would otherwise silently round fractional microseconds.
    _require(type(close_us) is int and 0 <= close_us <= 1440 * _MINUTE_US, "Invalid closing receipt delay")
    return close_us


def _minute(opening, high, low, close, volume, open_us, close_us):
    _require(type(volume) is int and 0 <= volume < 10**18, "Expected whole share volume")
    _opening_delay(volume, open_us)
    _closing_delay(close_us)
    bar = _Bar(_ticks(opening), _ticks(high), _ticks(low), _ticks(close), volume)
    _require(bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high, "Invalid minute price range")
    return Minute(bar, open_us, close_us)


def _read_sessions(data, issuers, zone):
    sessions = data["sessions"]
    _require(type(sessions) is list and _HISTORY < len(sessions) <= 5000, "Supply 241 to 5000 sessions")
    # Typed keys keep booleans from matching previously validated integer fields.
    minute = lru_cache(maxsize=4096, typed=True)(_minute)
    grid, total = {}, 0
    latest = previous = None
    for session in sessions:
        _require(type(session) is dict and session.keys() == {"start", "end", "observations"},
                 "Invalid segment fields")
        start, end = (_boundary(session[k], zone) for k in ("start", "end"))
        length = (end - start) // _MINUTE
        day = start.astimezone(zone).date()
        _require(_COUNT + 5 <= length <= 1440 and not length % 5
                 and _on_local_day(start, end - timedelta(microseconds=1), day, zone)
                 and (previous is None or previous < day), "Require ordered, distinct five-minute segments")
        previous = day
        observations = session["observations"]
        _require(type(observations) is dict and observations.keys() <= issuers.keys(),
                 "Unknown minute listing")
        total += length * len(observations)
        _require(total <= _MAX_ROWS, "Too many minute observations")
        rows, last_us = {}, 0
        for ticker in sorted(observations):
            raw = observations[ticker]
            _require(type(raw) is list and len(raw) == length, "Supply one observation per minute without gaps")
            values = []
            for i, record in enumerate(raw, start=1):
                _require(type(record) is list and len(record) == 7, "Expected seven minute fields")
                item = minute(*record)
                values.append(item)
                last_us = max(last_us, i * _MINUTE_US + item.close_us)
            rows[ticker] = tuple(values)
        if rows:
            received = start + timedelta(microseconds=last_us)
            latest = received if latest is None else max(latest, received)
        grid[day.isoformat()] = start, end, rows
    return grid, latest


def _pool(grid, issuers, test_start):
    training = Counter()
    testing = Counter()
    for day, (_, _, rows) in grid.items():
        (training if day < test_start else testing).update(rows.keys())
    eligible = [ticker for ticker in sorted(issuers) if training[ticker] >= _HISTORY]
    _require(eligible, "No listing has 240 supplied training sessions")
    common, excluded = [], []
    for day, (_, _, rows) in grid.items():
        if all(ticker in rows for ticker in eligible):
            common.append(day)
        else:
            _require(day < test_start, "Missing eligible listing in a test session")
            excluded.append(day)
    train = sum(day < test_start for day in common)
    _require(0 < train < len(common), "Require shared training sessions and at least one test session")
    return common, {
        "listings": {ticker: {
            "issuer": issuers[ticker], "training_sessions": training[ticker], "test_sessions": testing[ticker],
            "eligible": ticker in eligible, "reason": None if ticker in eligible else "short_history",
        } for ticker in sorted(issuers)},
        "eligible": eligible, "excluded": sorted(set(issuers) - set(eligible)),
        "supplied_sessions": len(grid), "training_sessions": train, "test_sessions": len(common) - train,
        "excluded_dates": excluded,
    }


def _opportunity(blocks, minimum, reward):
    label, stop, target, reasons, _ = _setup(blocks, minimum, reward)
    if reasons:
        return reasons[0], None
    bar = blocks[-1]
    # Relative volume per unit of proportional downside. The recorded stop
    # and close are integer ticks, so tied ratios stay tied across venues.
    score = Fraction(bar.volume * 20 * bar.close, sum(b.volume for b in blocks[:-1]) * (bar.close - stop))
    return None, (label, bar.close, stop, target, bar.close * bar.volume, score)


def _session(day, start, end, rows, minimum, reward, opportunity):
    signals = {i: [] for i in range(_COUNT, (end - start) // _MINUTE, 5)}
    excluded = Counter()
    for ticker, minutes in rows.items():
        blocks, receipts = [], []
        for i in range(5, len(minutes), 5):
            group = minutes[i - 5:i]
            receipts.append(max(j * _MINUTE_US + m.close_us for j, m in enumerate(group, start=i - 4)))
            bars = [m.bar for m in group]
            try:
                blocks.append(_block(bars))
            except ValueError:
                blocks.append("untraded_endpoint" if not bars[0].volume or not bars[-1].volume
                              else "untraded_extreme")
            if i < _COUNT:
                continue
            window = blocks[-21:]
            if max(receipts[-21:]) > i * _MINUTE_US + _DECISION_US:
                excluded["late_receipt"] += 1
            elif not bars[-1].volume:
                excluded["untraded_close"] += 1
            elif problem := next((b for b in window if isinstance(b, str)), None):
                excluded[problem] += 1
            else:
                reason, levels = opportunity(tuple(window), minimum, reward)
                if reason:
                    excluded[reason] += 1
                else:
                    signals[i].append(Candidate(ticker, i, *levels))
    return Session(day, start, end, rows, signals, dict(sorted(excluded.items())))


def _build(source, dates, eligible):
    opportunity = lru_cache(maxsize=1024)(_opportunity)
    sessions = []
    for day in dates:
        start, end, obs = source.grid[day]
        rows = {ticker: obs[ticker] for ticker in eligible}
        sessions.append(_session(day, start, end, rows, source.minimum, source.reward, opportunity))
    return sessions


def parse_panel(data: dict) -> Panel:
    """Validate the entire tape before building opportunities for the frozen pool."""
    try:
        _require(type(data) is dict and data.keys() == _FIELDS and type(data["format"]) is int
                 and data["format"] == 1 and type(data["synthetic"]) is bool,
                 "Expected version 1 minute panel")
        _require(re.fullmatch("[A-Z]{3}", data["currency"]) and type(data["cost_bps"]) is int
                 and 0 <= data["cost_bps"] <= 1000 and type(data["reward_multiple"]) is int
                 and data["reward_multiple"] in (1, 2), "Invalid currency, cost or reward multiple")
        capital = _ticks(data["capital"], low=0.01, high=10**15)
        fee = _ticks(data["fixed_fee"], low=0)
        minimum = _ticks(data["minimum_turnover"], low=0, high=5 * 10**30)
        test_start = _day(data["test_start"]).isoformat()
        issuers, lots = _listings(data)
        # The flag follows every control, even if a demo listing is excluded.
        synthetic = data["synthetic"] or any(
            f"{data['exchange']}:SPL_{key}" in issuers or f"demo-{key}" in issuers.values()
            for key in _DEMO_LABELS)
        grid, latest = _read_sessions(data, issuers, _zone(data["timezone"]))
        common, coverage = _pool(grid, issuers, test_start)
        eligible = coverage["eligible"]
        source = _Source(grid, tuple(common), tuple(eligible), issuers, lots, minimum, data["reward_multiple"])
        sessions = _build(source, common, eligible)
        return Panel(data["exchange"], data["currency"], data["timezone"], synthetic,
                     capital, data["cost_bps"], fee, test_start, {t: lots[t] for t in eligible},
                     {t: issuers[t] for t in eligible}, sessions, coverage, latest, source)
    except (TypeError, AttributeError, OverflowError):
        raise ValueError("Invalid minute panel field or clock") from None


def _demo_rows(index, day):
    volume, signal_volume = ((200_000, 600_000), (700_000, 700_000), (300_000, 450_000))[index]
    thin = day == 242
    higher = (day + index) % 3 != 1
    rows = []
    for i in range(150):
        if i < 100:
            prices = (100, 101, 99, 100, volume)
        elif i < 105:
            prices = (100, 102, 100, 102, signal_volume)
        elif i < 116:
            prices = (102, 103, 101, 102, 1 if thin and i >= 110 else 200_000)
        elif i == 116:
            prices = (102, 111, 101, 110, 200_000) if higher else (102, 103, 97, 98, 200_000)
        else:
            prices = (110, 111, 109, 110, 200_000) if higher else (98, 99, 97, 98, 200_000)
        rows.append([*prices, 1_000_000, 2_000_000])
    return rows


def demo_panel(venue: str) -> dict:
    """Construct repeatable competing selections and a thin opening on fictional weekdays."""
    _require(type(venue) is str and venue in _TERMS, "Choose us, uk, japan or india")
    name, opening, _, currency, _, lot, _ = _TERMS[venue]
    zone = _zone(name)
    exchange = _PROFILES[venue][0]
    listings = [{"ticker": f"{exchange}:SPL_{label}", "issuer": f"demo-{label}", "lot_size": lot}
                for label in _DEMO_LABELS]
    days = []
    day = date(2025, 12, 19)
    while len(days) < _HISTORY + 3:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    sessions = []
    for j, day in enumerate(reversed(days)):
        start = datetime.combine(day, opening, zone)
        sessions.append({
            "start": start.isoformat(), "end": (start + timedelta(minutes=150)).isoformat(),
            "observations": {item["ticker"]: _demo_rows(i, j) for i, item in enumerate(listings)},
        })
    return {
        "format": 1, "exchange": exchange, "currency": currency, "timezone": name, "synthetic": True,
        "capital": 200_000 if lot == 100 else 100_000, "cost_bps": 20, "fixed_fee": 1,
        "minimum_turnover": 50_000, "reward_multiple": 2, "test_start": days[2].isoformat(),
        "listings": listings, "sessions": sessions,
    }
