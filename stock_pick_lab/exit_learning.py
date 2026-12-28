"""Annual estimates of the return difference between earlier and scheduled sales."""

from collections import deque
from copy import deepcopy
from datetime import date
from fractions import Fraction
from sys import float_info

from .evidence import _require

_FEATURES = 7
_WIDTH = _FEATURES + 1
_MIN_PAIRS, _MIN_DATES, _PENALTY = 300, 120, 25


def _vector(features):
    _require(type(features) is tuple and len(features) == _FEATURES
             and all(type(x) in (float, int) and -3 <= x <= 3 for x in features),
             "Expected seven finite exit features in [-3, 3]")
    return (Fraction(1), *(Fraction(str(x)) for x in features))


def _value(amount):
    try:
        result = float(amount)
    except OverflowError:
        raise ValueError("Exit estimate outside numeric range") from None
    _require(result or not amount, "Exit estimate below numeric range")
    return result


def _solve(moments):
    """Exact elimination keeps a zero advantage from turning into a positive vote."""
    # At least one date and a positive penalty on every slope make the
    # normal matrix positive definite, even when several inputs coincide.
    rows = [row.copy() for row in moments]
    for i in range(1, _WIDTH):
        rows[i][i] += _PENALTY
    for i, row in enumerate(rows):
        pivot = row[i]
        for j in range(i + 1, len(row)):
            row[j] /= pivot
        for k, other in enumerate(rows):
            if k != i and other[i]:
                for j in range(i + 1, len(row)):
                    other[j] -= other[i] * row[j]
    return tuple(row[-1] for row in rows)


class ExitLearning:
    """One cost schedule. Predict each signal's decisions before submitting its outcomes."""

    def __init__(self):
        self._signal = self._terminal = self._through = None
        self._open = False
        self._pending = deque()
        self._annual = {}
        self._weights = None
        self._dates = self._pairs = self._empty = 0
        self._withheld = self._withheld_pairs = self._unresolved = 0
        self._gains = self._losses = 0
        self._moments = [[Fraction(0)] * (_WIDTH + 1) for _ in range(_WIDTH)]

    def _release(self, terminal, pairs):
        if not pairs:
            self._empty += 1
            return
        unresolved = sum(y is None for _, y in pairs)
        if unresolved:
            self._withheld += 1
            self._withheld_pairs += len(pairs)
            self._unresolved += unresolved
            return
        self._dates += 1
        self._pairs += len(pairs)
        self._through = terminal
        for inputs, y in pairs:
            self._gains += y > 0
            self._losses += y < 0
            # Average products, not features. A date has total mass one.
            for x, row in zip(inputs, self._moments, strict=True):
                if x:
                    weight = x / len(pairs)
                    for j, value in enumerate((*inputs, y)):
                        row[j] += weight * value

    def _freeze(self, year):
        while self._pending and self._pending[0][0].year < year:
            self._release(*self._pending.popleft())
        reasons = {
            "insufficient_pairs": self._pairs < _MIN_PAIRS,
            "insufficient_dates": self._dates < _MIN_DATES,
            "no_improvement": not self._gains,
            "no_deterioration": not self._losses,
        }
        blocked = [name for name, applies in reasons.items() if applies]
        weights = None if blocked else _solve(self._moments)
        self._annual[str(year)] = {
            "pairs": self._pairs, "dates": self._dates, "improved": self._gains, "worse": self._losses,
            "withheld_dates": self._withheld, "withheld_pairs": self._withheld_pairs,
            "unresolved_pairs": self._unresolved, "empty_dates": self._empty,
            "deferred_dates": len(self._pending), "last_terminal": str(self._through) if self._through else None,
            "supported": not blocked, "blocked_by": blocked,
            "prior": _value(self._moments[0][-1] / self._dates) if weights else None,
            "coefficients": list(map(_value, weights)) if weights else None,
        }
        self._weights = weights

    def begin(self, signal: date) -> None:
        """Use only complete pairs whose original window ended before January 1."""
        _require(not self._open and type(signal) is date and (self._signal is None or signal > self._signal),
                 "Finish the previous exit comparison and supply a later signal date")
        if self._signal is None or self._signal.year != signal.year:
            self._freeze(signal.year)
        self._signal, self._open = signal, True

    @property
    def prior(self) -> float | None:
        return self._annual[str(self._signal.year)]["prior"] if self._weights else None

    def predict(self, features: tuple[float, ...]) -> float | None:
        """Predict the change in net proceeds divided by the original purchase value."""
        _require(self._open, "Exit estimates require an open signal date")
        inputs = _vector(features)
        if self._weights is None:
            return None
        return _value(sum(x * b for x, b in zip(inputs, self._weights, strict=True)))

    def observe(self, terminal: date, pairs: list[tuple[tuple[float, ...] | None, float | None]]) -> None:
        """Submit every reviewed pair on this signal, even if a result is unavailable."""
        _require(self._open and type(terminal) is date and terminal > self._signal
                 and (self._terminal is None or terminal > self._terminal),
                 "Expected one increasing scheduled terminal per exit signal")
        _require(type(pairs) is list, "Supply a list of reviewed exit pairs")
        batch = []
        for pair in pairs:
            _require(type(pair) is tuple and len(pair) == 2, "Expected exit features and an outcome")
            features, y = pair
            _require(y is None or type(y) in (float, int) and -float_info.max <= y <= float_info.max,
                     "Expected a finite exit difference or an unresolved pair")
            # Missing breadth must withhold the whole date without inventing a predictor.
            if features is None and y is None:
                batch.append((None, None))
            else:
                batch.append((_vector(features), None if y is None else Fraction(str(y))))
        self._pending.append((terminal, batch))
        self._terminal, self._open = terminal, False

    def report(self) -> dict:
        return {
            "minimum_pairs": _MIN_PAIRS, "minimum_dates": _MIN_DATES, "penalty_per_slope": _PENALTY,
            "annual": deepcopy(self._annual),
            "limitations": [
                "Each fit uses earlier completed dates with equal date weight and a free intercept listed first.",
                "An unresolved comparison withholds all reviewed pairs from that signal date.",
                "Overlapping positions can share outcomes. Training support cannot establish future gains.",
            ],
        }
