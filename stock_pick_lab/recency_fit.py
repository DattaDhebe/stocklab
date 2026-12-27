"""Date-weighted residual regression for the two binary sale outcomes."""

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import lru_cache

from .arithmetic import research_arithmetic
from .horizon_learning import _decimal, _finite

_ZERO = Decimal(0)
_PRECISION = 160  # Keep guard digits before returning the standard 80-place fit.


@lru_cache(maxsize=32)
def _decay(days):
    # Cache only the fixed calendar factors, never any study inputs.
    with localcontext(prec=_PRECISION):
        return Decimal(2) ** (-Decimal(days) / 365)


def _moments(rows):
    """Sum within a date exactly, including the interaction of each score and outcome."""
    try:
        rows = iter(rows)
    except TypeError:
        raise ValueError("Expected an iterable of released sale errors") from None
    totals = [Fraction(0)] * 6
    count = 0
    for row in rows:
        if not isinstance(row, tuple) or len(row) != 3 or not all(map(_finite, row)):
            raise ValueError("Expected a finite Decimal feature, sale-rise error and profit error")
        x, rise, profit = map(Fraction, row)
        count += 1
        for i, value in enumerate((x, x * x, rise, x * rise, profit, x * profit)):
            totals[i] += value
    return count, totals


class RecentSales:
    """Each scheduled release adds one date of mass, split among retained sales.

    The caller performs issuer selection and the calendar-year activation check.
    A date with no retained sales advances the chronology but contributes no mass.
    """

    def __init__(self):
        self.sales = self.dates = 0
        self._release = self._origin = None
        self._weight = self._squared = _ZERO
        self._sums = (_ZERO,) * 6

    @research_arithmetic()
    def add_batch(self, release: date, rows) -> None:
        """Accept one complete batch in strictly increasing release order."""
        if type(release) is not date or self._release is not None and release <= self._release:
            raise ValueError("Expected a strictly later scheduled release date")
        n, totals = _moments(rows)
        if n:
            # Rebase all accumulated weights to the latest contributing release.
            # Old weights decay together and their squares decay by the squared factor.
            with localcontext(prec=_PRECISION):
                factor = _decay((release - self._origin).days) if self._origin else _ZERO
                weight = self._weight * factor + 1
                squared = self._squared * factor * factor + 1
                updated = tuple(old * factor + _decimal(total / n)
                                for old, total in zip(self._sums, totals, strict=True))
            self._origin = release
            self._weight, self._squared, self._sums = weight, squared, updated
            self.sales += n
            self.dates += 1
        self._release = release

    @property
    @research_arithmetic()
    def effective_dates(self):
        with localcontext(prec=_PRECISION):
            return float(self._weight ** 2 / self._squared) if self.dates else None

    @research_arithmetic()
    def predict(self, day: date, feature: Decimal) -> dict:
        """Return additive adjustments in gross, sale-rise, profit order."""
        if type(day) is not date or self._release is not None and day <= self._release:
            raise ValueError("All training releases must precede the forecast date")
        if not _finite(feature):
            raise ValueError("Expected a finite Decimal feature")
        eligible = self.sales >= 300 and self.dates >= 120
        score = (_ZERO,) * 3
        # Further decay to the signal date cancels from both normalized ratios.
        with localcontext(prec=_PRECISION):
            if eligible:
                scale = self.dates / self._weight
                b, xx, rise, xr, profit, xp = (value * scale for value in self._sums)
                a, c = self.dates + 120, xx + 25
                determinant = a * c - b * b
                left, right = c - b * feature, a * feature - b
                score = (_ZERO, (left * rise + right * xr) / determinant,
                         (left * profit + right * xp) / determinant)
        return {"sales": self.sales, "dates": self.dates, "eligible": eligible,
                "effective_dates": self.effective_dates, "score": tuple(+value for value in score)}
