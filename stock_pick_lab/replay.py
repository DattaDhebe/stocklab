"""Re-run a fixed stock screen through time using only completed daily bars."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from math import isfinite, sqrt
from statistics import fmean
from typing import TYPE_CHECKING

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .data import _valid_ohlc, _valid_price, _valid_volume
from .research import LOOKBACK

if TYPE_CHECKING:
    from .data import Bar
    from .research import Market


def _pct(value: float | None) -> float | None:
    return None if value is None else round(100 * value, 6)


def _wilson(wins: int, n: int) -> list[float] | None:
    if not n:
        return None
    z = 1.959963984540054
    center = wins + z**2 / 2
    offset = z * sqrt(wins * (1 - wins / n) + z**2 / 4)
    return [round(100 * (center + sign * offset) / (n + z**2), 4) for sign in (-1, 1)]


@dataclass(frozen=True)
class _Outcome:
    reason: str
    day: date
    net: float | None = None
    entry: float | None = None
    exit_price: float | None = None


@research_arithmetic()
def _fee(cost_bps: float) -> Decimal:
    return Decimal(str(cost_bps)) / 10_000


@research_arithmetic()
def _net_return(entry, exit_price, fee):
    # Subtract costs in price units before dividing. Even a small nonzero
    # difference changes the hit count, regardless of display precision.
    basis = Decimal(str(entry))
    difference = Decimal(str(exit_price)) - basis - basis * Decimal(str(fee))
    value = float(difference / basis)
    if not isfinite(value) or (difference and not value):
        raise ValueError("Trade return outside numeric range")
    return value


def _trade(bars: dict[date, Bar], dates: tuple[date, ...], pick: dict, fee: Decimal | float) -> _Outcome:
    """Freeze the original plan. Stop reading at exit, even if later bars are missing."""
    stop, target = pick["stop"], pick["target"]
    if stop is None or target is None or not 0 < stop < target:
        return _Outcome("invalid_plan", dates[0])
    entry = None
    for day in dates:
        bar = bars.get(day)
        if bar is None or bar.date != day or bar.key != pick["ticker"]:
            return _Outcome("missing_or_inactive_bar", day, entry=entry)
        if entry is None:
            if not _valid_price(bar.open):
                return _Outcome("invalid_ohlc", day)
            if not stop < bar.open < target:
                return _Outcome("open_outside_plan", day)
        if not _valid_ohlc(bar):
            return _Outcome("invalid_ohlc", day, entry=entry)
        if not _valid_volume(bar.volume):
            return _Outcome("invalid_volume", day, entry=entry)
        if bar.volume == 0:
            return _Outcome("missing_or_inactive_bar", day, entry=entry)
        if entry is None:
            entry = bar.open

        if bar.open <= stop:
            price, reason = bar.open, "gap_stop"
        elif bar.open >= target:
            price, reason = bar.open, "gap_target"
        elif bar.low <= stop:
            price = stop
            reason = "both_stop_first" if bar.high >= target else "stop"
        elif bar.high >= target:
            price, reason = target, "target"
        elif day == dates[-1]:
            price, reason = bar.close, "time"
        else:
            continue
        return _Outcome(reason, day, _net_return(entry, price, fee), entry, price)
    raise AssertionError("Expected a nonempty holding window")


def _path(returns: list[float | None]) -> dict:
    """An unknown period breaks the compounded path. Never interpolate missing fills."""
    if any(change is not None and not isfinite(change) for change in returns):
        raise ValueError("Expected a finite return or a missing window")
    wealth = peak = 1.0
    drawdown = 0.0
    complete = bool(returns) and None not in returns
    for change in returns:
        if change is None:
            break
        wealth *= max(0.0, 1 + change)
        if not isfinite(wealth * 100):
            raise ValueError("Compounded return outside numeric range. Check price adjustments.")
        peak = max(peak, wealth)
        drawdown = max(drawdown, 1 - wealth / peak)
    return {
        "complete_windows": len(returns) - returns.count(None),
        "total_return_pct": _pct(wealth - 1) if complete else None,
        "max_drawdown_pct": _pct(drawdown) if complete else None,
    }


@dataclass
class _Book:
    windows: list[float | None] = field(default_factory=list)
    reasons: Counter = field(default_factory=Counter)
    wins: int = 0
    resolved: int = 0
    unresolved_after_entry: int = 0
    abstentions: int = 0
    gains: float = 0.0
    losses: float = 0.0

    def add(self, outcomes: list[_Outcome], slots: int) -> None:
        self.abstentions += not outcomes
        net = 0.0
        complete = True
        for outcome in outcomes:
            self.reasons[outcome.reason] += 1
            if outcome.reason == "open_outside_plan":
                continue  # This slot stays in cash. No substitution lower down the ranking.
            if outcome.net is None:
                self.unresolved_after_entry += outcome.entry is not None
                complete = False
                continue
            self.resolved += 1
            self.wins += outcome.net > 0
            self.gains += max(0, outcome.net)
            self.losses += max(0, -outcome.net)
            net += outcome.net
        self.windows.append(net / slots if complete else None)

    def report(self) -> dict:
        skipped = self.reasons["open_outside_plan"]
        n = self.resolved
        unresolved = self.reasons.total() - n - skipped
        return {
            "signals": self.reasons.total(),
            "skips": skipped,
            "abstentions": self.abstentions,
            "unresolved": unresolved,
            "unresolved_before_entry": unresolved - self.unresolved_after_entry,
            "unresolved_after_entry": self.unresolved_after_entry,
            "outcomes": dict(self.reasons),
            "resolved_trades": n,
            "wins": self.wins,
            "hit_rate_pct": _pct(self.wins / n) if n else None,
            "wilson_95_pct": _wilson(self.wins, n),
            "mean_trade_net_pct": _pct((self.gains - self.losses) / n) if n else None,
            "profit_factor": round(self.gains / self.losses, 6) if self.losses else None,
            **_path(self.windows),
        }


def _matched(picks: list, other: list) -> dict:
    pairs = [(a, b) for a, b in zip(picks, other, strict=True) if a is not None and b is not None]
    return {
        "matched_windows": len(pairs),
        "excluded_windows": len(picks) - len(pairs),
        "picks_mean_pct": _pct(fmean(a for a, _ in pairs)) if pairs else None,
        "baseline_mean_pct": _pct(fmean(b for _, b in pairs)) if pairs else None,
        "mean_excess_pp": _pct(fmean(a - b for a, b in pairs)) if pairs else None,
    }


def backtest(market: Market, limit: int = 3, horizon: int = 5, cost_bps: float = 20.0,
             *, include_series: bool = False) -> dict:
    """Compare ranked WATCH picks against all WATCH stocks and an optional benchmark."""
    if type(include_series) is not bool:
        raise ValueError("include_series must be a boolean")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer from 1 to 50")
    if type(horizon) is not int or not 1 <= horizon <= 252:
        raise ValueError("horizon must be an integer from 1 to 252")
    if type(cost_bps) not in (int, float) or not 0 <= cost_bps <= 1000:
        raise ValueError("cost_bps must be a number from 0 to 1000")

    if hasattr(market, "evidence"):
        raise ValueError("Use compare-strategies for evidence with actions and venue costs")
    lookback = getattr(market, "lookback", LOOKBACK)
    fee = _fee(cost_bps)
    dates = market.sessions
    picks, pool = _Book(), _Book()
    bench = market.series.get(market.benchmark, {}) if market.benchmark else {}
    benchmark_returns = []
    recent = deque(maxlen=5)
    empty = 0
    gaps = []
    signals = range(lookback - 1, len(dates) - horizon, horizon)
    for i in signals:
        period = dates[i + 1 : i + 1 + horizon]
        candidates = market.candidates(i)
        watch = [r for r in candidates if r["status"] == "WATCH"]
        if gap := decision_gap(market, i, candidates, min(limit, len(watch))):
            gaps.append(gap)
        empty += not watch
        outcomes = [_trade(market.series[r["ticker"]], period, r, fee) for r in watch]
        picks.add(outcomes[:limit], limit)
        pool.add(outcomes, max(limit, len(watch)))
        for row, result in zip(watch[:limit], outcomes[:limit], strict=True):
            recent.append({
                "ticker": row["ticker"], "signal_date": dates[i].isoformat(),
                "next_session": period[0].isoformat(), "entry": result.entry,
                "stop": row["stop"], "target": row["target"],
                "outcome_date": result.day.isoformat(), "outcome": result.reason,
                "exit": result.exit_price, "net_return": result.net, "net_pct": _pct(result.net),
            })
        if market.benchmark:
            # The index remains invested even if all picks exited early.
            available = all((bar := bench.get(day)) is not None and bar.date == day
                            and bar.key == market.benchmark and _valid_ohlc(bar)
                            and _valid_volume(bar.volume) for day in period)
            benchmark_returns.append(_net_return(bench[period[0]].open, bench[period[-1]].close, fee)
                                     if available else None)

    warnings = [
        "Hypothetical daily fills. Price limits, liquidity, taxes and slippage can change outcomes.",
        ("Hit rate counts profitable resolved trades. The Wilson interval assumes independent "
         "trades and can understate uncertainty for correlated picks."),
    ]
    windows = len(picks.windows)
    if not windows:
        warnings.append(f"Need at least {lookback + horizon} observed sessions for one window.")
    elif not picks.resolved:
        warnings.append("No resolved picks. A cash return cannot establish selection skill.")
    if None in pool.windows or None in benchmark_returns:
        warnings.append("Incomplete outcomes. Affected totals are unavailable. Matched means and "
                        "resolved-trade statistics may be biased by missing data.")
    if gaps:
        warnings.append("Missing decision inputs may change the watchlist. See decision_coverage.")
    report = {
        "limit": limit, "horizon_sessions": horizon, "round_trip_cost_bps": cost_bps,
        "windows": windows, "windows_without_watch": empty,
        "decision_coverage": decision_coverage(windows, gaps),
        "first_signal": dates[lookback - 1].isoformat() if windows else None,
        "last_window_end": dates[lookback - 1 + windows * horizon].isoformat() if windows else None,
        "unused_sessions_after_warmup": max(0, len(dates) - lookback - windows * horizon),
        "picks": picks.report(), "watch_pool": pool.report(),
        "benchmark": ({"ticker": market.benchmark, **_path(benchmark_returns)}
                      if market.benchmark else None),
        "vs_watch_pool": _matched(picks.windows, pool.windows),
        "vs_benchmark": _matched(picks.windows, benchmark_returns) if market.benchmark else None,
        "recent_picks": list(recent), "warnings": warnings,
    }
    if include_series:
        report["series"] = {
            "start": report["first_signal"],
            "dates": [dates[i + horizon].isoformat() for i in signals],
            "normal": {f"top_{limit}": picks.windows, "eligible_pool": pool.windows,
                       "benchmark": benchmark_returns if market.benchmark else None},
        }
    return report
