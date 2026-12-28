"""Daily, point-in-time screens on a single venue and a user-chosen cutoff."""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
from math import isfinite, lcm, log, sqrt, ulp
from statistics import fmean, pstdev

from .arithmetic import research_arithmetic
from .data import Bar, _valid_ohlc, _valid_price, _valid_volume
from .demo import is_demo

LOOKBACK = 200
POLICY = "trend-momentum-relative-volume-v1"
FULL_POLICY = "full-pool-risk-trend-v1"


def _invalid_token(reason, value):
    """Keep valid IDs unchanged and never pass malformed numbers to the JSON encoder."""
    # Preserve scalar distinctions, even outside JSON's numeric range. Unknown
    # objects represent unusable observations and must never invoke a custom repr.
    kind = type(value)
    if kind is int:
        token = hex(value)
    elif kind is float:
        token = value.hex()
    elif kind in (bool, Decimal, str):
        token = str(value)
    else:
        token = None
    return [reason, kind.__name__, token]


@dataclass(frozen=True, slots=True)
class _AdjustedBar(Bar):
    """Retain the decision-time source quote and composed action factor for exact comparisons."""

    original: Bar
    factor: Fraction


def _signal_price(bar, field):
    """Compare decimals in consistent signal units even when a split ratio recurs."""
    if isinstance(bar, _AdjustedBar):
        price = Fraction(str(getattr(bar.original, field))) * bar.factor
        if (bar.key != bar.original.key or bar.date != bar.original.date
                or getattr(bar, field) != float(price)):
            raise ValueError("Inconsistent adjusted price history")
        return price
    return Fraction(str(getattr(bar, field)))


def _scaled_ticks(prices):
    """Put decimal and ratio-adjusted quotes on an exact common scale."""
    ratios = [(price if isinstance(price, Fraction) else Decimal(str(price))).as_integer_ratio()
              for price in prices]
    scale = lcm(*(d for _, d in ratios))
    return [n * (scale // d) for n, d in ratios], scale


def _ticks(prices):
    return _scaled_ticks(prices)[0]


def _relative_strength(start, close, index_start, index_close, shares: int | Fraction = 1) -> float:
    """Compare price growth exactly before reporting a percentage relative to the index."""
    start, close, index_start, index_close = _ticks((start, close, index_start, index_close))
    stock = close * index_start * shares.numerator
    reference = start * index_close * shares.denominator
    return 100 * (stock - reference) / reference


def _volatility(prices):
    """Return the daily log volatility percentage and policy band for 20 index moves."""
    pct = 100 * pstdev(log(b / a) for a, b in pairwise(prices))
    # A rounded price ratio can reverse a strict comparison. Near a boundary
    # recompute the statistic before classifying, without a tolerance band.
    if min(abs(pct - 1.5), abs(pct - 2)) < 1e-10:
        with research_arithmetic():
            moves = [(b / a).ln() for a, b in pairwise(Decimal(str(p)) for p in prices)]
            mean = sum(moves) / 20
            pct = 100 * (sum((x - mean) ** 2 for x in moves) / 20).sqrt()
            return float(pct), "high" if pct > 2 else "elevated" if pct > Decimal("1.5") else "normal"
    return pct, "high" if pct > 2 else "elevated" if pct > 1.5 else "normal"


def _range_bounds(window):
    bars = window[-15:]
    adjusted = any(isinstance(bar, _AdjustedBar) for bar in bars)
    for prior, bar in pairwise(bars):
        if adjusted:
            close = _signal_price(prior, "close")
            yield max(_signal_price(bar, "high"), close), min(_signal_price(bar, "low"), close)
        else:
            yield max(bar.high, prior.close), min(bar.low, prior.close)


def protection_levels(window: list[Bar], multiple: int) -> tuple[Fraction, Fraction]:
    """Return the exact ATR14 stop and two-risk target for a long position."""
    if len(window) < 15 or type(multiple) is not int or multiple <= 0:
        raise ValueError("Expected 15 or more bars and a positive whole ATR multiple")
    # Convert just the 14 range endpoints and the final close. Keep the
    # numerator intact until both levels are formed, even for recurring means.
    quotes = [_signal_price(window[-1], "close")]
    for bounds in _range_bounds(window):
        quotes.extend(bounds)
    ticks, scale = _scaled_ticks(quotes)
    risk = multiple * (sum(ticks[1::2]) - sum(ticks[2::2]))
    price = 14 * ticks[0]
    return Fraction(price - risk, 14 * scale), Fraction(price + 2 * risk, 14 * scale)


def _compare(a, b):
    return (a > b) - (a < b)


def _mean_order(prices, fast, slow, a, b, exact=None):
    # All quotes are positive. Decimal conversion, fsum and division can
    # each move a mean by a few floating-point steps. Near that boundary
    # compare the sums, never treating a tolerance as an equality rule.
    if abs(a - b) > 16 * ulp(max(a, b)):
        return _compare(a, b)
    if exact is not None:
        # A split can leave a recurring fraction on every prior bar. Even
        # identical displayed prices may conceal a strict ordering.
        units = exact(slow)
    else:
        values = prices[-slow:]
        if values.count(values[-1]) == slow:
            return 0
        units = _ticks(values)
    return _compare(sum(units[-fast:]) * slow, sum(units) * fast)


def _record_order(prices, f, fast, slow, exact=None):
    a = prices[-1] if fast == 1 else f[f"sma_{fast}"]
    b = f[f"sma_{slow}"]
    order = _mean_order(prices, fast, slow, a, b, exact)
    # Keep ordinary screen records byte-compatible. Preserve a correction
    # wherever the displayed values alone would imply a different relation.
    if order != _compare(a, b):
        name = "close" if fast == 1 else f"sma_{fast}"
        f.setdefault("sma_relations", {})[f"{name}_vs_sma_{slow}"] = order
    return order


def _close_order(close, features, period):
    return features.get("sma_relations", {}).get(
        f"close_vs_sma_{period}", _compare(close, features[f"sma_{period}"]))


def _trend_parts(close, features):
    fast = _close_order(close, features, 50)
    slow = features.get("sma_relations", {}).get(
        "sma_50_vs_sma_200", _compare(features["sma_50"], features["sma_200"]))
    return fast, slow


def trend_relation(close: float, features: dict) -> int:
    """Return 1 for close > SMA50 > SMA200, -1 for the reverse and 0 otherwise."""
    fast, slow = _trend_parts(close, features)
    return fast if fast == slow else 0


def stop_distance(row: dict) -> dict | None:
    """Measure the original long stop against one day of trailing log volatility."""
    if row.get("status") != "WATCH":
        return None
    close, stop = row.get("close"), row.get("stop")
    vol_pct = row["features"].get("log_volatility_20_pct")
    if (not all(type(v) in (int, float) and isfinite(v) for v in (close, stop, vol_pct))
            or not 0 < stop < close or vol_pct <= 1e-10):
        return None
    gap_pct = (close - stop) / close * 100
    sigma = gap_pct / vol_pct
    return {"gap_pct": gap_pct, "daily_log_volatility_pct": vol_pct,
            "sigma": sigma, "capped_input": min(4., sigma / 4)}


def _below_lower_band(closes, mean, sd, exact=None):
    last, band = closes[-1], mean - 2 * sd
    if abs(last - band) > 16 * ulp(max(last, mean)):
        return last < band
    # Compare exact squared distances without a rounded square root.
    units = exact(20) if exact is not None else _ticks(closes[-20:])
    total = sum(units)
    distance = total - 20 * units[-1]
    return distance > 0 and distance**2 > 4 * (20 * sum(x * x for x in units) - total**2)


def _daily_rules(window: list[Bar], f: dict, exact=None) -> None:
    closes = [b.close for b in window]
    last = closes[-1]
    mean = fmean(closes[-20:])
    sd = pstdev(closes[-20:])
    strength = last / f["sma_50"] + f["sma_50"] / f["sma_200"] - 2
    prior_high = max(b.high for b in window[-21:-1])
    f.update(sma_20=mean, prior_high_20=prior_high, close_stddev_20=sd,
             trend_strength=round(strength, 8),
             risk_adjusted_trend=round(strength * mean / sd, 8) if sd else None)
    for n in (7, 14, 20):
        moves = [b - a for a, b in pairwise(closes[-n - 1:])]
        total = fmean(map(abs, moves))
        f[f"rsi_{n}"] = 100 * fmean(max(m, 0) for m in moves) / total if total else None
    fast, slow = _trend_parts(last, f)
    trend = fast > 0 and slow > 0
    short_order = _record_order(closes, f, 1, 20, exact)
    long_order = _close_order(last, f, 200)
    reference = max(closes[-127], closes[-253])
    positive = last > reference
    breakout = last > prior_high
    if exact is not None:
        if last == reference:
            prices = exact(253)
            positive = prices[-1] > max(prices[-127], prices[-253])
        if trend and last == prior_high:
            breakout = Fraction(str(last)) > max(exact(21, "high")[:-1])
    volume = (f["relative_volume"] or 0) >= 1
    f["daily_rules"] = {
        "trend": {"entry": trend, "exit": fast < 0 or slow < 0},
        "swing_breakout": {"entry": trend and volume and breakout, "exit": short_order < 0},
        "positional_momentum": {"entry": positive and long_order > 0,
                                "exit": not positive or long_order < 0},
        "mean_reversion": {"entry": long_order > 0 and _below_lower_band(closes, mean, sd, exact),
                           "exit": short_order >= 0 or long_order < 0},
    }


def _features(bars: list[Bar], index: list[Bar] | None, exact=None) -> dict:
    prices = [b.close for b in bars]
    last = prices[-1]
    returns = [log(b / a) for a, b in pairwise(prices[-21:])]
    vol = pstdev(returns)
    momentum = last / prices[-64] - 1
    if exact is not None and last == prices[-64]:
        history = exact(64)
        momentum = float(history[-1] / history[0] - 1)
    mean_volume = fmean(b.volume for b in bars[-21:-1])
    ranges = [high - low for high, low in _range_bounds(bars)]
    atr = float(sum(ranges) / 14) if isinstance(ranges[0], Fraction) else fmean(ranges)
    relative = _relative_strength(prices[-64], last, index[0].close, index[-1].close) if index else None
    features = {
        "sma_50": fmean(prices[-50:]),
        "sma_200": fmean(prices[-200:]),
        "momentum_63_pct": momentum * 100,
        "log_volatility_20_pct": vol * 100,
        "drawdown_from_63_high_pct": (last / max(prices[-63:]) - 1) * 100,
        "volatility_adjusted_momentum": momentum / (vol * sqrt(63)) if vol > 1e-12 else None,
        "atr_14": atr,
        "relative_volume": bars[-1].volume / mean_volume if mean_volume else None,
        "mean_traded_value_20_proxy": fmean(b.close * b.volume for b in bars[-20:]),
        "relative_strength_63_pct": relative,
    }
    _record_order(prices, features, 1, 50, exact)
    _record_order(prices, features, 1, 200, exact)
    _record_order(prices, features, 50, 200, exact)
    return features


def _rank(watch: list[dict], selector: str = "legacy") -> None:
    """Equal-weight midranks within the eligible cross section, including ties."""
    fields = (("trend_strength", 1), ("risk_adjusted_trend", 1), ("relative_volume", 1)) \
        if selector == "full" else (("momentum_63_pct", 1), ("log_volatility_20_pct", -1),
                                    ("relative_volume", 1))
    rank_sums = [0] * len(watch)
    for field, direction in fields:
        values = sorted(direction * r["features"][field] for r in watch)
        for i, row in enumerate(watch):
            x = direction * row["features"][field]
            twice_rank = bisect_left(values, x) + bisect_right(values, x) - 1
            if selector == "full":
                rank_sums[i] += twice_rank
                row["components"][field] = (50 * twice_rank / (len(values) - 1)
                                            if len(values) > 1 else 100.0)
            else:
                row["components"][field] = round(50 * (twice_rank + 1) / len(values), 4)
    for total, row in zip(rank_sums, watch, strict=True):
        if selector == "full":
            row["score"] = 50 * total / (len(fields) * (len(watch) - 1)) if len(watch) > 1 else 100.0
        else:
            row["score"] = round(fmean(row["components"].values()), 4)


class Market:
    """Use only one exchange's observed dates. Never pad absent sessions."""

    _features = staticmethod(_features)

    def _exact_prices(self, window):
        """Raw bars already preserve the decimal inputs used for equalities."""
        return

    def __init__(self, bars: list[Bar], as_of: date, benchmark: str | None = None,
                 exchange: str | None = None, min_turnover: float = 0, *, selector: str = "legacy"):
        if selector not in ("legacy", "full"):
            raise ValueError("Unknown selector")
        self.selector = selector
        if not isfinite(min_turnover) or min_turnover < 0:
            raise ValueError("min-turnover must be finite and non-negative")
        self.min_turnover = min_turnover
        if exchange is not None and not exchange.strip():
            raise ValueError('Empty exchange code')
        if benchmark is not None and not benchmark.strip():
            raise ValueError('Empty benchmark')
        self.as_of = as_of
        self.benchmark = benchmark.strip().upper() if benchmark else None
        if self.benchmark and not self.benchmark.startswith("INDEX:"):
            raise ValueError("benchmark must be INDEX:SYMBOL")
        venues = {b.exchange for b in bars if b.date <= as_of and b.exchange != "INDEX"}
        if not venues:
            raise ValueError("No stock observations through the requested cutoff")
        if exchange is None and len(venues) > 1:
            raise ValueError("Choose one --exchange for this run: " + ", ".join(sorted(venues)))
        self.exchange = exchange.strip().upper() if exchange else next(iter(venues))
        if self.exchange not in venues:
            raise ValueError("No bars for that exchange through the cutoff")
        self.series: dict[str, dict[date, Bar]] = {}
        dates = set()
        for b in bars:
            if b.date > as_of or (b.exchange != self.exchange and b.key != self.benchmark):
                continue
            history = self.series.setdefault(b.key, {})
            if b.date in history:
                raise ValueError(f"Duplicate bar for {b.key} on {b.date}")
            history[b.date] = b
            if b.exchange == self.exchange:
                dates.add(b.date)
        self.sessions = tuple(sorted(dates))
        self.first = {k: min(v) for k, v in self.series.items() if k != self.benchmark}
        # Demo detection hashes bars. Keep malformed (possibly unhashable) values
        # out of those hashes without dropping a listing or hiding its symbol.
        self.synthetic = any(is_demo([
            b if _valid_volume(b.volume) and _valid_ohlc(b)
            else replace(b, open=0, high=0, low=0, close=0, volume=-1)
            for b in history.values()
        ]) for history in self.series.values())
        self.warnings = [
            "Observed dates only. Verify calendar, completed bars, currency, corporate actions and membership.",
            "Historical research only. Scores are ranks. No validated probability or execution authority.",
        ]
        if self.synthetic:
            self.warnings.insert(0, "Synthetic demo detected. These prices cannot establish investment performance.")
        if self.sessions[-1] != as_of:
            self.warnings.append("No bar on the requested cutoff. Current watchlist withheld.")
        if not self.benchmark:
            self.warnings.append("No benchmark provided. Relative strength and benchmark tests unavailable.")
        elif self.benchmark not in self.series:
            self.warnings.append("Requested benchmark absent. Current watchlist withheld.")
        elif any(not self._benchmark_available(d) for d in self.sessions):
            self.warnings.append("Benchmark coverage incomplete. Check session alignment.")

    def _benchmark_available(self, day: date) -> bool:
        quote = getattr(self, "_raw", self.series).get(self.benchmark, {}).get(day)
        return quote is not None and _valid_volume(quote.volume) and _valid_ohlc(quote)

    @property
    def lookback(self) -> int:
        return 253 if self.selector == "full" else LOOKBACK

    @property
    def policy(self) -> str:
        return FULL_POLICY if self.selector == "full" else POLICY

    def input_digest(self, cutoff: date) -> str:
        digest = sha256()
        for key, history in sorted(self.series.items()):
            for day in sorted(d for d in history if d <= cutoff):
                b = history[day]
                if not isinstance(b, Bar) or b.key != key or b.date != day:
                    raise ValueError("Bar does not match its listing and session")
                prices = [float(p) if _valid_price(p) else _invalid_token("invalid_ohlc", p)
                          for p in (b.open, b.high, b.low, b.close)]
                shares = b.volume if _valid_volume(b.volume) else _invalid_token("invalid_volume", b.volume)
                row = [key, day.isoformat(), *prices, shares]
                digest.update(json.dumps(row, allow_nan=False, separators=(",", ":")).encode() + b"\n")
        return digest.hexdigest()

    def context(self) -> dict:
        warnings = self.warnings.copy()
        if len(self.sessions) < self.lookback:
            warnings.append(f"Require {self.lookback} sessions to rank stocks.")
        if not hasattr(self, "_input_id"):
            self._input_id = self.input_digest(self.as_of)
        return {
            "policy": self.policy, "exchange": self.exchange,
            "schema_version": 1, "input_id": self._input_id, "lookback": self.lookback,
            "probability_available": False,
            "target_scope": "Illustrative two-risk target. Five-session economic plans have no target.",
            "as_of": self.as_of.isoformat(), "last_session": self.sessions[-1].isoformat(),
            "observed_sessions": len(self.sessions), "listings_seen": len(self.first),
            "benchmark": self.benchmark, "min_turnover": self.min_turnover,
            "data_kind": "synthetic_or_mixed" if self.synthetic else "user_supplied_unverified",
            "warnings": warnings,
        }

    def candidates(self, index: int) -> list[dict]:
        """Rebuild the complete cross section at one historical close."""
        if not 0 <= index < len(self.sessions):
            raise ValueError("Session outside the available range")
        days = self.sessions[max(0, index - self.lookback + 1):index + 1]
        day = days[-1]
        bench = self.series.get(self.benchmark, {})
        aligned = None
        if self.benchmark and len(days) >= 64 and all(
                d in bench and self._benchmark_available(d) for d in days[-64:]):
            aligned = [bench[d] for d in days[-64:]]
        rows = []
        for ticker, first in self.first.items():
            if first > day:
                continue
            history = self.series[ticker]
            # Split-adjusted prices and volumes can exceed the raw input bounds.
            # Check the corresponding raw bars at this decision cutoff only.
            raw = getattr(self, "_raw", self.series).get(ticker, {})
            bar = history.get(day)
            reasons = []
            row = {
                "ticker": ticker, "status": "NO_TRADE", "score": None,
                "close": bar.close if bar and day in raw and _valid_ohlc(raw[day]) else None,
                "stop": None, "target": None,
                "features": {}, "components": {}, "reasons": reasons,
            }
            rows.append(row)
            if bar is None:
                reasons.append("missing_session")
            if len(days) < self.lookback or first > days[0]:
                reasons.append("short_history")
            elif any(d not in history or d not in raw for d in days):
                reasons.append("history_gap")
            if any(d in raw and not _valid_ohlc(raw[d]) for d in days):
                reasons.append("invalid_ohlc")
            if any(d in raw and not _valid_volume(raw[d].volume) for d in days):
                reasons.append("invalid_volume")
            if reasons:
                continue
            window = [history[d] for d in days]
            exact = self._exact_prices(window)
            f = row["features"] = self._features(window, aligned, exact)
            full = self.selector == "full"
            if full:
                _daily_rules(window, f, exact)
                if (f["relative_volume"] or 0) < 1:
                    reasons.append("below_average_volume")
            if self.benchmark and not aligned:
                reasons.append("benchmark_gap")
            if trend_relation(bar.close, f) != 1:
                reasons.append("trend_filter")
            if not full and f["momentum_63_pct"] <= 0:
                reasons.append("nonpositive_momentum")
            if f["risk_adjusted_trend" if full else "volatility_adjusted_momentum"] is None:
                reasons.append("unmeasurable_volatility")
            if any(raw[d].volume == 0 for d in (days if full else days[-21:])):
                reasons.append("inactive_session")
            if f["mean_traded_value_20_proxy"] < self.min_turnover:
                reasons.append("below_turnover_floor")
            stop, target = protection_levels(window, 3 if full else 2)
            price = Fraction(Decimal(str(bar.close)))
            if not 0 < (price - stop) * 10 <= price:
                reasons.append("invalid_or_wide_stop")
            if not reasons:
                row.update(status="WATCH", stop=float(stop), target=float(target))
                reasons.extend(["close_above_sma50_above_sma200",
                                "volume_at_least_mean" if full else "positive_63_session_momentum",
                                "active_volume", "stop_within_10pct"])
        _rank([r for r in rows if r["status"] == "WATCH"], self.selector)
        return sorted(rows, key=lambda r: (r["score"] is None, -(r["score"] or 0), r["ticker"]))

    def _current(self) -> list[dict]:
        rows = self.candidates(len(self.sessions) - 1)
        if self.sessions[-1] != self.as_of:
            for row in rows:
                row.update(status="NO_TRADE", stop=None, target=None, score=None, components={})
                row["reasons"] = ["cutoff_missing"]
        return rows

    def overview(self) -> dict:
        rows = self._current()
        population = {}
        for row in sorted(rows, key=lambda r: r["ticker"]):
            population.setdefault(row.get("issuer") or row["ticker"], row)
        covered = [r for r in population.values() if r["features"]]
        def breadth(period):
            n = len(covered)
            above = sum(_close_order(r["close"], r["features"], period) > 0 for r in covered)
            return {"above": above, "measured": n,
                    "pct": round(100 * above / n, 2) if n else None}
        return {
            "context": self.context(),
            "regime": self._regime(covered, len(population)),
            "breadth_at_last_session": {"sma50": breadth(50), "sma200": breadth(200)},
            "missing_or_short": len(population) - len(covered),
            "breadth_population": len(population),
            "watch": sum(r["status"] == "WATCH" for r in rows),
            "benchmark_sessions_matched": (
                sum(self._benchmark_available(d) for d in self.sessions)
                if self.benchmark else None
            ),
        }

    def _regime(self, known: list[dict], count: int) -> dict:
        unknown = count - len(known)
        above = sum(_close_order(r["close"], r["features"], 200) > 0 for r in known)
        bounds = [round(100 * x / count, 4) for x in (above, above + unknown)] if count else None
        result = {"version": 1, "population": count, "unknown": unknown,
                  "sma200_bounds_pct": bounds, "diagnostic": "unavailable",
                  "reference_multiplier": None, "applied": False,
                  "scope": "Supplied listings only. Missing issuer links count separately."}
        index = self.series.get(self.benchmark, {})
        days = self.sessions[-253:]
        if (len(days) != 253 or days[-1] != self.as_of or not count or unknown
                or any(d not in index or not self._benchmark_available(d) for d in days)):
            return result
        closes = [index[d].close for d in days]
        volatility_pct, band = _volatility(closes[-21:])
        sma = fmean(closes[-200:])
        if _mean_order(closes, 1, 200, closes[-1], sma) <= 0 or band == "high":
            diagnostic, multiplier = "cash", 0.0
        elif 2 * above < count or band == "elevated":
            diagnostic, multiplier = "reduced", 0.5
        else:
            diagnostic, multiplier = "unchanged", 1.0
        return {**result, "diagnostic": diagnostic, "reference_multiplier": multiplier,
                "benchmark_sma_200": sma, "benchmark_daily_volatility_20_pct": volatility_pct}

    def _history(self, ticker: str) -> dict:
        """Count the usable tail on the supplied calendar, capped at this selector's warmup."""
        series = getattr(self, "_raw", self.series).get(ticker, {})
        evidence = getattr(self, "evidence", None)
        usable = 0
        reason, last_break = None, None
        for day in reversed(self.sessions[-self.lookback:]):
            if day < self.first[ticker]:
                reason = "before_listing"
            elif day not in series:
                reason = "missing_price"
            elif not _valid_ohlc(series[day]):
                reason = "invalid_ohlc"
            elif not _valid_volume(series[day].volume):
                reason = "invalid_volume"
            elif self.selector == "full" and not series[day].volume:
                reason = "inactive_session"
            elif evidence is not None:
                session = evidence._source.calendar[day]
                at = evidence.cutoff if day == evidence.sessions[-1] else session.decision
                if not session.valid_at(at):
                    reason = "calendar_unavailable"
                elif day not in evidence._inventory:
                    reason = "actions_unknown"
                elif (ticker, day) in evidence._unresolved_actions:
                    reason = "action_unresolved"
            if reason:
                last_break = day.isoformat()
                break
            usable += 1
        if not reason and usable < self.lookback:
            reason = "beginning_of_data"
        return {"usable_tail": usable, "shortfall": self.lookback - usable,
                "last_break": last_break, "break_reason": reason}

    def health(self) -> dict:
        """Report limitations without claiming a feed or the market calendar is verified."""
        count = sum(self._history(ticker)["shortfall"] == 0 for ticker in self.first)
        result = {"context": self.context(), "feed_verified": False,
                  "latest_session_matches_cutoff": self.sessions[-1] == self.as_of,
                  "complete_histories": count, "history_sufficient": count > 0}
        if hasattr(self, "evidence"):
            return {**result, "evidence": self.evidence.health()}
        days = self.sessions
        missing = {key: len(days) - bisect_left(days, first) - len(self.series[key])
                   for key, first in self.first.items()}
        return {**result, "calendar": "observed_only", "missing_per_listing": missing,
                "source_rows_in_scope": sum(len(history) for history in self.series.values()),
                "known_at": None, "actions_verified": False, "issuer_links_verified": False}

    def explain(self, ticker: str) -> dict:
        row = self.analyze(ticker)
        return {"context": row["context"], "ticker": row["ticker"], "status": row["status"],
                "rejected": row["status"] == "NO_TRADE", "reasons": row["reasons"],
                "features": row["features"], "min_turnover": self.min_turnover,
                "required_sessions": self.lookback, "history": self._history(row["ticker"])}

    def screen(self, limit: int = 5) -> dict:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        rows = self._current()
        watch = [r for r in rows if r["status"] == "WATCH"]
        rejected = [r for r in rows if r["status"] == "NO_TRADE"]
        return {
            "context": self.context(), "watch_count": len(watch), "excluded_count": len(rejected),
            "rejection_counts": dict(Counter(code for r in rejected for code in r["reasons"])),
            "watchlist": watch[:limit],
            "excluded_examples": [{"ticker": r["ticker"], "reasons": r["reasons"]}
                                  for r in rejected[:5]],
        }

    def analyze(self, ticker: str) -> dict:
        key = ticker.strip().upper()
        if key not in self.first:
            raise ValueError("Unknown stock for this snapshot. Use EXCHANGE:SYMBOL.")
        row = next(r for r in self._current() if r["ticker"] == key)
        entry = None
        if row["status"] == "WATCH":
            if hasattr(self, "evidence"):
                entry = ("Economic policy checks the next open, costs, liquidity and risk. "
                         "Use paper_plan for constraints. Exit at stop or fifth close.")
            else:
                entry = "Target replay only. Next session open strictly between stop and target."
        return {"context": self.context(), **row, "hypothetical_entry": entry}
