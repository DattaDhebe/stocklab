"""Compare a January correction with the rolling one on identical ranked offers."""

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from fractions import Fraction

from .horizon_learning import revise


@dataclass
class _Counts:
    offers: int = 0
    dates: int = 0
    last: date | None = None
    frozen: int = 0
    rolling: int = 0
    added: int = 0
    removed: int = 0

    def include(self, day, before, after):
        self.offers += 1
        self.dates += day != self.last
        self.last = day
        self.frozen += before
        self.rolling += after
        self.added += after and not before
        self.removed += before and not after

    def rate(self, count):
        return Fraction(100 * count, self.offers)

    def report(self):
        return {
            "offers": self.offers, "dates": self.dates,
            "frozen_kept": self.frozen, "rolling_kept": self.rolling,
            "added": self.added, "removed": self.removed,
            "frozen_rate_pct": float(self.rate(self.frozen)) if self.offers else None,
            "rolling_rate_pct": float(self.rate(self.rolling)) if self.offers else None,
            "update_gap_pp": float(self.rate(self.rolling - self.frozen)) if self.offers else None,
        }


@dataclass
class _Offers:
    first_day: date | None = None
    first: _Counts = field(default_factory=_Counts)
    later: _Counts = field(default_factory=_Counts)
    abstained: int = 0
    uncompared: int = 0

    def include(self, day, frozen, rolling):
        if rolling is None:
            self.abstained += 1
        elif frozen is None:
            self.uncompared += 1
        else:
            if self.first_day is None:
                self.first_day = day
            group = self.first if day == self.first_day else self.later
            group.include(day, frozen["judgment"] == "kept", rolling["judgment"] == "kept")

    def report(self):
        a, b = self.first, self.later
        frozen = rolling = gap = None
        if b.offers:
            fixed_change = b.rate(b.frozen) - a.rate(a.frozen)
            actual_change = b.rate(b.rolling) - a.rate(a.rolling)
            # The rolling fit can already differ on the first date if
            # observations were released between January 1 and that signal.
            frozen, rolling = float(fixed_change), float(actual_change)
            gap = float(actual_change - fixed_change)
        return {
            "offers": self.abstained + self.uncompared + a.offers + b.offers,
            "abstained": self.abstained, "uncompared": self.uncompared,
            "first_scored_date": self.first_day.isoformat() if self.first_day else None,
            "first_date": a.report(), "later": b.report(),
            "frozen_rate_change_pp": frozen, "update_gap_change_pp": gap, "rolling_rate_change_pp": rolling,
        }


class AnnualUpdates:
    """One frozen fit across both views. Retain only counts from earlier years."""

    def __init__(self):
        self._years = {}
        self._fit = None

    def start(self, cutoff, through, fit, *, warmup):
        stats = fit.predict(Decimal(0))
        status = "warmup_year" if warmup else "ready" if stats["eligible"] else "insufficient_history"
        self._fit = deepcopy(fit) if status == "ready" else None
        self._all, self._first = _Offers(), _Offers()
        self._years[str(cutoff.year)] = ({
            "cutoff": cutoff.isoformat(), "training_through": through.isoformat() if through else None,
            "training_sales": stats["sales"], "training_dates": stats["dates"], "status": status,
        }, self._all, self._first)

    def project(self, day, forecast, feature, rolling, *, first_offer):
        frozen = None
        if self._fit is not None and rolling is not None:
            frozen = revise(forecast, self._fit.predict(feature)["score"])
        self._all.include(day, frozen, rolling)
        if first_offer:
            self._first.include(day, frozen, rolling)
        return frozen

    def report(self):
        return {year: {**info, "all": offers.report(), "first_per_issuer": first.report()}
                for year, (info, offers, first) in self._years.items()}
