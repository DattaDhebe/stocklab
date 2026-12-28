"""Separate repeat issuer signals from first offers before looking at outcomes."""

from collections import deque

from .evidence import _require

_ARMS = ("direction_first", "profit_first")


def _identifier(value):
    return type(value) is str and bool(value) and value.strip() == value


class Spacing:
    """Track reservations for each ranking across all signal dates, including pending ones."""

    def __init__(self, length: int):
        _require(type(length) is int and length > 0, "Expected a positive spacing horizon")
        self._length = length
        self._last = -1
        self._active = {arm: set() for arm in _ARMS}
        self._expiries = deque()

    def add(self, i: int, orders: dict[str, tuple[str, ...]],
            issuers: dict[str, str]) -> dict[str, dict[str, tuple[str, ...]]]:
        """Partition each original shortlist in rank order using that session's issuer map."""
        _require(type(i) is int and i > self._last, "Expected increasing nonnegative session indices")
        _require(isinstance(orders, dict) and orders.keys() == set(_ARMS), "Expected both ranking lists")
        _require(isinstance(issuers, dict) and all(_identifier(k) and _identifier(v) for k, v in issuers.items()),
                 "Expected ticker and issuer identifiers")
        for names in orders.values():
            _require(isinstance(names, tuple) and len(names) <= 3
                     and all(_identifier(k) and k in issuers for k in names)
                     and len({issuers[k] for k in names}) == len(names),
                     "Expected up to three mapped tickers with distinct issuers per ranking")

        # Fixed-length reservations expire in creation order. Repeats cannot
        # renew them, and the last covered session is still a repeat.
        while self._expiries and self._expiries[0][0] < i:
            _, arm, issuer = self._expiries.popleft()
            self._active[arm].remove(issuer)
        result = {}
        for arm in _ARMS:
            first, repeat = [], []
            for ticker in orders[arm]:
                issuer = issuers[ticker]
                if issuer in self._active[arm]:
                    repeat.append(ticker)
                else:
                    first.append(ticker)
                    self._active[arm].add(issuer)
                    self._expiries.append((i + self._length, arm, issuer))
            result[arm] = {"first": tuple(first), "repeat": tuple(repeat)}
        self._last = i
        return result


class DisjointWindows:
    """Count a maximum set of disjoint closed windows supplied in finish order."""

    def __init__(self):
        self._start = self._end = self._retained_end = -1
        self._count = 0

    @property
    def count(self) -> int:
        return self._count

    def add(self, i: int, end: int) -> None:
        _require(type(i) is int and type(end) is int and self._start < i <= end and self._end <= end,
                 "Expected increasing session starts and nondecreasing window ends")
        self._start, self._end = i, end
        # Keep the earliest finish still compatible with all retained windows.
        if i > self._retained_end:
            self._count += 1
            self._retained_end = end
