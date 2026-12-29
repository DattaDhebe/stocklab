"""Historical fifth-close models on a fixed span of venue release sessions."""

from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .arithmetic import research_arithmetic
from .cash_fit import Ridge
from .evidence import _require
from .hold_review import Pair
from .validation import _digest

_SPAN = 252
_HALF = _SPAN // 2
_ZERO = Decimal(0)


@dataclass(frozen=True)
class Estimate:
    support: dict
    halves: tuple
    status: str
    coefficients: tuple

    @property
    def ready(self):
        return bool(self.coefficients)

    @property
    def approved(self):
        return self.status == "approved"

    def predict(self, features):
        if not self.ready:
            return None
        vector = Pair(features, None, None).inputs("distance")
        return sum(a * b for a, b in zip(self.coefficients, (Decimal(1), *vector), strict=True))


@dataclass(frozen=True)
class _Release:
    signal: int
    due: int
    rows: tuple
    gain: Fraction | None
    unknown: int


def _past(releases):
    releases = list(releases)
    scored = [r for r in releases if r.gain is not None]
    n = sum(len(r.rows) for r in scored)
    unknown = sum(r.unknown for r in releases)
    gain = sum(r.gain for r in scored) / len(scored) if scored else None
    return {"dates": len(scored), "pairs": n, "unknown_requests": unknown,
            "gain_bps": float(gain) if gain is not None else None,
            "supported": len(scored) >= 60 and n >= 150,
            "positive": gain is not None and gain > 0}


def _status(beta, halves):
    if not beta:
        return "no_fit"
    if any(h["unknown_requests"] for h in halves):
        return "unknown_recent"
    if not all(h["supported"] for h in halves):
        return "short_history"
    return "approved" if all(h["positive"] for h in halves) else "nonpositive"


def _stage(signal, due, pairs, frozen):
    rows, gains, unknown = [], [], 0
    for p in pairs:
        target = p.label("ordinary")
        if target is not None:
            rows.append((p.inputs("distance"), target))
        if frozen.ready:
            request = frozen.predict(p.features) < 0
            if target is None:
                unknown += request
            else:
                gains.append(Fraction(-target if request else _ZERO))
    return _Release(signal, due, tuple(rows), sum(gains) / len(gains) if gains else None, unknown)


def _moments(rows):
    # Divide once after summing. Rounding each 1/n weight separately can
    # turn exactly neutral days into a tiny negative sale forecast.
    columns = tuple(zip(*((Decimal(1), *x, y) for x, y in rows), strict=True))
    return [[sum(a * b for a, b in zip(left, right, strict=True)) / len(rows)
             for right in columns[j:]] for j, left in enumerate(columns[:-1])]


class Rolling:
    """One queue per horizon and fee schedule. Never refit a prior review decision."""

    def __init__(self, days, length):
        self.days, self.length = days, length
        self.pending = deque()
        self.recent = deque()
        self.first = self.last = self.previous = None
        self._moments = {}

    def _release(self, i):
        while self.pending and self.pending[0].due < i:
            r = self.pending.popleft()
            if r.rows:
                self.first = self.first or self.days[r.signal]
                self.last = self.days[r.signal]
            self.recent.append(r)
        while self.recent and self.recent[0].due < i - _SPAN:
            self._moments.pop(self.recent.popleft().due, None)

    def _solve(self, sample):
        # Cache each date's weighted normal equations. Recombine only active
        # dates so even round-off from expired observations cannot leak in.
        model = Ridge(8)
        for r in sample:
            if r.due not in self._moments:
                self._moments[r.due] = _moments(r.rows)
            for j, (row, terms) in enumerate(zip(model.matrix, self._moments[r.due], strict=True)):
                for k, value in enumerate(terms, start=j):
                    row[k] += value
        model.dates = len(sample)
        return model.solve()

    @research_arithmetic()
    def push(self, i, pairs):
        _require(0 <= i < len(self.days) - self.length and (self.previous is None or i > self.previous),
                 "Expected ordered signals with a locked exit window")
        self.previous = i
        self._release(i)
        sample = [r for r in self.recent if r.rows]
        n = sum(len(r.rows) for r in sample)
        span = (self.last - self.first).days if self.last else 0
        beta = ()
        if (i >= _SPAN and span >= 1095 and n >= 300 and len(sample) >= 120
                and {y > 0 for r in sample for _, y in r.rows if y} == {True, False}):
            beta = self._solve(sample)
        halves = tuple(_past(r for r in self.recent if (r.due >= i - _HALF) == newer)
                       for newer in (False, True))
        support = {"dates": len(sample), "observations": n, "history_days": span,
                   "first_due": str(self.days[sample[0].due]) if sample else None,
                   "last_due": str(self.days[sample[-1].due]) if sample else None,
                   "fit_id": _digest(list(map(str, beta))) if beta else None}
        frozen = Estimate(support, halves, _status(beta, halves), beta)
        self.pending.append(_stage(i, i + self.length, pairs, frozen))
        return frozen
