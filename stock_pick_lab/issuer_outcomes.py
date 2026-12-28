"""Describe issuer concentration without retaining individual offers or publishing identities."""

from collections import Counter
from fractions import Fraction

from .evidence import _label, _require

_STATES = ("completed", "unfilled", "skipped", "unresolved")


class IssuerOutcomes:
    """Keep one pair of completed and winning counts per original issuer."""

    def __init__(self):
        self._states = Counter()
        self._issuers = {}
        self._wins = 0

    def add(self, issuer: str, status: str, won: bool | None) -> None:
        _require(type(issuer) is str, "Expected an issuer identifier")
        _label(issuer)
        _require(type(status) is str and status in _STATES, "Unexpected offer status")
        _require(type(won) is bool if status == "completed" else won is None,
                 "Supply a boolean win label only for completed sales")
        self._states[status] += 1
        count, wins = self._issuers.setdefault(issuer, (0, 0))
        if status == "completed":
            self._issuers[issuer] = count + 1, wins + won
            self._wins += won

    def report(self) -> dict:
        """Omit each completed issuer once, leaving every other fill unchanged."""
        completed = self._states["completed"]
        issuers = largest = 0
        rates = Fraction()
        low = high = None
        for count, wins in self._issuers.values():
            if not count:
                continue
            issuers += 1
            largest = max(largest, count)
            rates += Fraction(wins, count)
            if count < completed:
                remaining = Fraction(self._wins - wins, completed - count)
                low = remaining if low is None else min(low, remaining)
                high = remaining if high is None else max(high, remaining)
        return {
            "offered": self._states.total(), **{key: self._states[key] for key in _STATES}, "wins": self._wins,
            "offered_issuers": len(self._issuers), "completed_issuers": issuers,
            "largest_completed_share_pct": 100 * largest / completed if completed else None,
            "largest_completed_count": largest,
            "equal_issuer_win_rate_pct": float(100 * rates / issuers) if issuers else None,
            "omit_one_win_rate_range_pct": [float(100 * low), float(100 * high)] if issuers >= 2 else None,
            "omit_one_remaining_min": completed - largest,
        }
