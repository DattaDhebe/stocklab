"""Exact two-feature offsets on released, issuer-spaced research outcomes."""

from datetime import date
from decimal import Decimal

from .deviation_fit import DeviationFit, _valid
from .evidence import _require


def _shared_gap(rows):
    """Supply the same breadth feature to the two independent probability fits."""
    try:
        sales = iter(rows)
    except TypeError:
        raise ValueError("Expected a batch of released sales") from None
    common = None
    for row in sales:
        _require(isinstance(row, tuple) and len(row) == 4,
                 "Expected a score, breadth gap, rise error and profit error")
        feature, gap, rise, profit = row
        _require(_valid(gap, -4, 4) and (common is None or gap == common),
                 "Expected one scaled breadth gap per release")
        common = gap
        yield feature, gap, gap, rise, profit


class BreadthFit:
    """Give each nonempty release one unit of weight, shared across its sales.

    The caller supplies the prior session's scaled gap, reserves issuer slots
    and applies the first-year guard. The two outcomes use the existing exact
    ridge solver with penalties of 120 on the intercept and 25 on each slope.
    """

    def __init__(self):
        self._fit = DeviationFit()
        self._release = None

    @property
    def sales(self) -> int:
        return self._fit.sales

    @property
    def dates(self) -> int:
        return self._fit.dates

    def add_batch(self, release: date, rows) -> None:
        """Advance the release clock only after validating the entire batch."""
        _require(type(release) is date and (self._release is None or release > self._release),
                 "Breadth batches require strictly increasing release dates")
        self._fit.add_batch(_shared_gap(rows))
        self._release = release

    def predict(self, day: date, base_feature: Decimal, breadth_feature: Decimal) -> dict:
        """Return gross, sale-rise and net-profit corrections, keeping gross at zero."""
        _require(type(day) is date and (self._release is None or day > self._release),
                 "Only use outcomes released before the forecast date")
        result = self._fit.predict(base_feature, breadth_feature, breadth_feature)
        result["score"] = result.pop("adjustments")
        return result
