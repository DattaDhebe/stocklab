"""Expanding, date-weighted probability corrections for earlier momentum."""

from collections import Counter, deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_learning import revise
from .horizon_metrics import _check_exit
from .sale_integrity import check_incomplete

_MIN_SALES, _MIN_DATES, _PENALTY = 300, 120, 25
_ZERO = Decimal(0)


def _feature(context, name):
    _require(isinstance(context, dict) and name in context, "Supply the dated momentum context")
    value = context[name]
    if value is None:
        return None
    _require(type(value) is int or type(value) is float and isfinite(value), "Expected finite momentum")
    return min(3, max(-3, value))


def _decimal(value):
    return Decimal(value.numerator) / value.denominator


class _Fit:
    """Two ridge slopes without an intercept. Market-only fixes the peer input to zero."""

    def __init__(self, peers):
        self.peers = peers
        self.through = None
        self.dates = self.sales = 0
        self.xx = self.yy = Fraction(_PENALTY)
        self.xy = Fraction(0)
        self.x_errors = [Fraction(0)] * 2
        self.y_errors = [Fraction(0)] * 2
        self.states = Counter()

    def release(self, terminal, rows):
        # Exact sums preserve date weights, including thirds, regardless of row order.
        count = sum(not self.peers or peer is not None for _, peer, _ in rows)
        if not count:
            return
        for x, peer, errors in rows:
            if self.peers and peer is None:
                continue
            y = peer if self.peers else Fraction(0)
            self.xx += x * x / count
            self.xy += x * y / count
            self.yy += y * y / count
            for i, error in enumerate(errors):
                self.x_errors[i] += x * error / count
                self.y_errors[i] += y * error / count
        self.dates += 1
        self.sales += count
        self.through = terminal

    def counts(self):
        return {"training_sales": self.sales, "training_dates": self.dates,
                "training_through": self.through.isoformat() if self.through else None}

    @research_arithmetic()
    def predict(self, forecast, market, peer, warmup, fallback, source):
        if fallback is None:
            status = "abstained"
        elif market is None:
            status = "missing_market"
        elif self.peers and peer is None:
            status = "missing_peer"
        elif warmup:
            status = "warmup_year"
        elif self.dates < _MIN_DATES or self.sales < _MIN_SALES:
            status = "insufficient_history"
        else:
            status = "adjusted"
            source = "peers" if self.peers else "market"
            x = Fraction(str(market))
            y = Fraction(str(peer)) if self.peers else Fraction(0)
            # Compute [x, y] times the inverse of the penalized moment matrix.
            det = self.xx * self.yy - self.xy**2
            wx, wy = (x * self.yy - y * self.xy) / det, (y * self.xx - x * self.xy) / det
            sale, profit = (_decimal(wx * a + wy * b)
                            for a, b in zip(self.x_errors, self.y_errors, strict=True))
            # Each fit revises the frozen forecast directly, never the other fit.
            fallback = revise(forecast, (_ZERO, sale, profit))
        self.states[status] += 1
        return fallback, {**self.counts(), "status": status, "source": source}


@dataclass(frozen=True, eq=False)
class Decision:
    """One forecast at the unmodified signal clock, with its training snapshot."""

    day: date
    market_feature: float | None
    peer_feature: float | None
    market: dict
    peers: dict
    models: dict | None
    warmup: bool = False

    def report(self) -> dict:
        estimates = None
        if self.models:
            estimates = {
                name: {"gross": float(row["gross"]), "sale_rise": float(row["sale_rise"]),
                       "profit": float(row["profit"]), "judgment": row["judgment"]}
                for name, row in self.models.items()
            }
        return {"signal_date": self.day.isoformat(), "warmup": self.warmup, "market_feature": self.market_feature,
                "peer_feature": self.peer_feature, "market": self.market.copy(),
                "peers": self.peers.copy(), "models": estimates}


class PeerWalk:
    """Use one instance per horizon. Only fully observed ordinary sales enter either fit."""

    def __init__(self):
        self._market, self._peers = _Fit(False), _Fit(True)
        self._day = self._first_year = self._end = self._last_terminal = None
        self._signals = 0
        self._waiting = deque()
        self._open = {}

    def begin(self, day: date):
        """Advance even on missed signals. Never use labels due on this same date."""
        _require(type(day) is date and (self._day is None or day > self._day), "Signal dates must increase")
        if self._first_year is None:
            self._first_year = day.year
        self._signals += 1
        self._day, self._end = day, None
        self._open.clear()
        while self._waiting and self._waiting[0][0] < day:
            end, rows = self._waiting.popleft()
            self._market.release(end, rows)
            self._peers.release(end, rows)

    def project(self, forecast: dict, context: dict) -> Decision:
        _require(self._day is not None and isinstance(forecast, dict), "Expected a dated frozen forecast")
        market, peer = _feature(context, "market_feature"), _feature(context, "peer_feature")
        warmup = self._day.year == self._first_year
        raw = source = original = models = None
        if forecast.get("judgment") != "abstained":
            raw = revise(forecast, (_ZERO,) * 3)
            _require(raw["judgment"] == forecast.get("judgment"), "Changed original projection")
            source = "original"
            original = raw["sale_rise"], raw["profit"]
        base, first = self._market.predict(forecast, market, peer, warmup, raw, source)
        full, second = self._peers.predict(forecast, market, peer, warmup, base, first["source"])
        if raw:
            models = {"original": raw, "market": base.copy(), "peers": full.copy()}
        decision = Decision(self._day, market, peer, first, second, models, warmup)
        # Store the original probabilities separately from the caller's model dictionaries.
        self._open[decision] = original
        return decision

    def record(self, decision: Decision, terminal: date, original: dict):
        """Queue residuals against original probabilities from the terminal vintage only."""
        _require(isinstance(decision, Decision) and decision in self._open
                 and type(terminal) is date and terminal > self._day, "Wrong decision or terminal date")
        _require((self._end is None and (self._last_terminal is None or terminal > self._last_terminal))
                 or terminal == self._end, "Expected one increasing terminal date per signal")
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
        raw = self._open[decision]
        if raw and decision.market_feature is not None and original["coverage"]["complete"]:
            for cost in ("normal", "doubled"):
                if cost == "doubled" and cost not in original:
                    continue
                case = original.get(cost)
                _require(isinstance(case, dict) and case.get("status") in
                         ("completed", "unfilled", "unresolved", "skipped"), "Expected original sale status")
                if case["status"] == "completed":
                    _check_exit(case)
                else:
                    check_incomplete(case)
            sale = original["normal"]
            if sale["status"] == "completed":
                labels = sale.get("sale_rise"), sale.get("win")
                _require(all(type(y) is bool for y in labels), "Expected binary price and net outcomes")
                errors = tuple(int(y) - Fraction(p) for y, p in zip(labels, raw, strict=True))
                x = Fraction(str(decision.market_feature))
                y = Fraction(str(decision.peer_feature)) if decision.peer_feature is not None else None
                if not self._waiting or self._waiting[-1][0] != terminal:
                    self._waiting.append((terminal, []))
                self._waiting[-1][1].append((x, y, errors))
        self._last_terminal = self._end = terminal
        del self._open[decision]

    def report(self) -> dict:
        return {
            "method": "prior-momentum-errors-v1", "automatic_promotion": False,
            "warmup_year": self._first_year, "minimum_sales": _MIN_SALES, "minimum_dates": _MIN_DATES,
            "penalty_per_slope": _PENALTY, "planned_signals": self._signals,
            "last_signal": self._day.isoformat() if self._day else None,
            "projected": self._market.states.total(),
            "market": {**self._market.counts(), "adjustment_counts": dict(self._market.states)},
            "peers": {**self._peers.counts(), "adjustment_counts": dict(self._peers.states)},
        }
