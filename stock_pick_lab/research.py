"""Daily, point-in-time screens on a single venue and a user-chosen cutoff."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date
from itertools import pairwise
from math import isfinite, log, sqrt
from statistics import fmean, pstdev

from .data import Bar
from .demo import is_demo

LOOKBACK = 200
POLICY = "trend-momentum-relative-volume-v1"


def _features(bars: list[Bar], index: list[Bar] | None) -> dict:
    prices = [b.close for b in bars]
    last = prices[-1]
    returns = [log(b / a) for a, b in pairwise(prices[-21:])]
    vol = pstdev(returns)
    momentum = last / prices[-64] - 1
    mean_volume = fmean(b.volume for b in bars[-21:-1])
    atr = fmean(
        max(b.high, a.close) - min(b.low, a.close)
        for a, b in pairwise(bars[-15:])
    )
    relative = None
    if index:
        relative = (1 + momentum) / (index[-1].close / index[0].close) - 1
    return {
        "sma_50": fmean(prices[-50:]),
        "sma_200": fmean(prices),
        "momentum_63_pct": momentum * 100,
        "log_volatility_20_pct": vol * 100,
        "drawdown_from_63_high_pct": (last / max(prices[-63:]) - 1) * 100,
        "volatility_adjusted_momentum": momentum / (vol * sqrt(63)) if vol > 1e-12 else None,
        "atr_14": atr,
        "relative_volume": bars[-1].volume / mean_volume if mean_volume else None,
        "mean_traded_value_20_proxy": fmean(b.close * b.volume for b in bars[-20:]),
        "relative_strength_63_pct": relative * 100 if relative is not None else None,
    }


def _rank(watch: list[dict]) -> None:
    """Equal-weight midranks within the eligible cross section, including ties."""
    for field, direction in (("momentum_63_pct", 1), ("log_volatility_20_pct", -1),
                             ("relative_volume", 1)):
        values = sorted(direction * r["features"][field] for r in watch)
        for row in watch:
            x = direction * row["features"][field]
            midrank = (bisect_left(values, x) + bisect_right(values, x)) / 2
            row["components"][field] = round(100 * midrank / len(values), 4)
    for row in watch:
        row["score"] = round(fmean(row["components"].values()), 4)


class Market:
    """Use only one exchange's observed dates. Never pad absent sessions."""

    def __init__(self, bars: list[Bar], as_of: date, benchmark: str | None = None,
                 exchange: str | None = None, min_turnover: float = 0):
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
        self.synthetic = any(is_demo(list(history.values())) for history in self.series.values())
        self.warnings = [
            "Observed dates only. Verify calendar, completed bars, currency, corporate actions and membership.",
            "Historical research only. Scores are ranks. No validated probability or execution authority.",
        ]
        if self.synthetic:
            self.warnings.insert(0, "Synthetic demo detected. These prices cannot establish investment performance.")
        if self.sessions[-1] != as_of:
            self.warnings.append("No bar on the requested cutoff. Current watchlist withheld.")
        if len(self.sessions) < LOOKBACK:
            self.warnings.append(f"Require {LOOKBACK} sessions to rank stocks.")
        if not self.benchmark:
            self.warnings.append("No benchmark provided. Relative strength and benchmark tests unavailable.")
        elif self.benchmark not in self.series:
            self.warnings.append("Requested benchmark absent. Current watchlist withheld.")
        elif any(d not in self.series[self.benchmark] for d in self.sessions):
            self.warnings.append("Benchmark coverage incomplete. Check session alignment.")

    def context(self) -> dict:
        return {
            "policy": POLICY, "exchange": self.exchange,
            "as_of": self.as_of.isoformat(), "last_session": self.sessions[-1].isoformat(),
            "observed_sessions": len(self.sessions), "listings_seen": len(self.first),
            "benchmark": self.benchmark, "min_turnover": self.min_turnover,
            "data_kind": "synthetic_or_mixed" if self.synthetic else "user_supplied_unverified",
            "warnings": self.warnings,
        }

    def candidates(self, index: int) -> list[dict]:
        """Rebuild the complete cross section at one historical close."""
        if not 0 <= index < len(self.sessions):
            raise ValueError("Session outside the available range")
        days = self.sessions[max(0, index - LOOKBACK + 1):index + 1]
        day = days[-1]
        bench = self.series.get(self.benchmark, {})
        aligned = None
        if self.benchmark and len(days) >= 64 and all(d in bench for d in days[-64:]):
            aligned = [bench[d] for d in days[-64:]]
        rows = []
        for ticker, first in self.first.items():
            if first > day:
                continue
            history = self.series[ticker]
            bar = history.get(day)
            reasons = []
            row = {
                "ticker": ticker, "status": "NO_TRADE", "score": None,
                "close": bar.close if bar else None, "stop": None, "target": None,
                "features": {}, "components": {}, "reasons": reasons,
            }
            rows.append(row)
            if bar is None:
                reasons.append("missing_session")
            if len(days) < LOOKBACK or first > days[0]:
                reasons.append("short_history")
            elif any(d not in history for d in days):
                reasons.append("history_gap")
            if reasons:
                continue
            window = [history[d] for d in days]
            f = row["features"] = _features(window, aligned)
            if self.benchmark and not aligned:
                reasons.append("benchmark_gap")
            if not bar.close > f["sma_50"] > f["sma_200"]:
                reasons.append("trend_filter")
            if f["momentum_63_pct"] <= 0:
                reasons.append("nonpositive_momentum")
            if f["volatility_adjusted_momentum"] is None:
                reasons.append("unmeasurable_volatility")
            if any(b.volume == 0 for b in window[-21:]):
                reasons.append("inactive_session")
            if f["mean_traded_value_20_proxy"] < self.min_turnover:
                reasons.append("below_turnover_floor")
            risk = 2 * f["atr_14"]
            if not 0 < risk <= 0.10 * bar.close:
                reasons.append("invalid_or_wide_stop")
            if not reasons:
                row.update(status="WATCH", stop=bar.close - risk, target=bar.close + 2 * risk)
                reasons.extend(["close_above_sma50_above_sma200", "positive_63_session_momentum",
                                "active_volume", "stop_within_10pct"])
        _rank([r for r in rows if r["status"] == "WATCH"])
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
        covered = [r for r in rows if r["features"]]
        def breadth(period):
            n = len(covered)
            above = sum(r["close"] > r["features"][f"sma_{period}"] for r in covered)
            return {"above": above, "measured": n,
                    "pct": round(100 * above / n, 2) if n else None}
        return {
            "context": self.context(),
            "breadth_at_last_session": {"sma50": breadth(50), "sma200": breadth(200)},
            "missing_or_short": len(rows) - len(covered),
            "watch": sum(r["status"] == "WATCH" for r in rows),
            "benchmark_sessions_matched": (
                sum(d in self.series.get(self.benchmark, {}) for d in self.sessions)
                if self.benchmark else None
            ),
        }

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
        return {
            "context": self.context(), **row,
            "hypothetical_entry": (
                "Next session open only if strictly between stop and target. Levels use the signal close."
                if row["status"] == "WATCH" else None
            ),
        }
