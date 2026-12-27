"""Diagnostic probability residuals against a frozen score and each estimate's own prior."""

from decimal import Decimal, localcontext
from fractions import Fraction

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_learning import _decimal, _finite

_TARGETS = ("sale_rise", "profit")
_ZERO = (Decimal(0),) * 3


def _valid(value, low, high):
    return _finite(value) and -1300 <= value.as_tuple().exponent <= 1300 and low <= value <= high


@research_arithmetic()
def features(score: Decimal, original: dict, prior: dict) -> tuple[Decimal, Decimal, Decimal]:
    """Use score_feature's centered score and the two uncorrected Decimal models."""
    _require(_valid(score, -4, 4), "Expected the scaled direction score")
    _require(all(isinstance(model, dict) and all(_valid(model.get(key), 0, 1) for key in _TARGETS)
                 for model in (original, prior)), "Expected original probabilities and their frozen priors")
    with localcontext(prec=1600):
        rise, profit = (min(Decimal(4), max(Decimal(-4), 10 * (original[key] - prior[key])))
                        for key in _TARGETS)
    return score, rise, profit


def _solve(dates, moments):
    x, z, xx, xz, zz, y, xy, zy = moments
    # Eliminate the penalized intercept before solving for the two slopes.
    # The positive penalties keep the system nonsingular for constant inputs.
    mass = dates + 120
    a, b, c = xx + 25 - x * x / mass, xz - x * z / mass, zz + 25 - z * z / mass
    left, right = xy - x * y / mass, zy - z * y / mass
    determinant = a * c - b * b
    score = (left * c - right * b) / determinant
    deviation = (right * a - left * b) / determinant
    return (y - x * score - z * deviation) / mass, score, deviation


class DeviationFit:
    """Accumulate one vote per released signal date without retaining sales.

    The caller supplies each completed cohort once, strictly after maturity,
    and applies the separate calendar-year warmup before using adjustments.
    """

    def __init__(self):
        self.sales = self.dates = 0
        self._moments = [(Fraction(0),) * 8 for _ in _TARGETS]
        self._weights = None

    def add_batch(self, rows):
        """Add (*features, rise error, profit error) for one date, actual minus original."""
        try:
            rows = iter(rows)
        except TypeError:
            raise ValueError("Expected a batch of completed sales") from None
        totals = [[Fraction(0)] * 8 for _ in _TARGETS]
        count = 0
        for row in rows:
            _require(isinstance(row, tuple) and len(row) == 5
                     and all(_valid(v, -4, 4) for v in row[:3])
                     and all(_valid(v, -1, 1) for v in row[3:]),
                     "Expected three scaled features and two probability errors")
            x, rise, profit, rise_error, profit_error = map(Fraction, row)
            for sums, z, y in zip(totals, (rise, profit), (rise_error, profit_error), strict=True):
                for i, value in enumerate((x, z, x * x, x * z, z * z, y, x * y, z * y)):
                    sums[i] += value
            count += 1
        if count:
            # Average products within each date, preserving within-date variation.
            # Commit only after every row has passed validation.
            self._moments = [tuple(a + b / count for a, b in zip(previous, batch, strict=True))
                             for previous, batch in zip(self._moments, totals, strict=True)]
            self.sales += count
            self.dates += 1
            self._weights = None

    def _solution(self):
        if self.sales < 300 or self.dates < 120:
            return None
        if self._weights is None:
            self._weights = tuple(_solve(self.dates, totals) for totals in self._moments)
        return self._weights

    @research_arithmetic()
    def coefficients(self) -> dict | None:
        """Return detached (intercept, score, own deviation) estimates once supported."""
        weights = self._solution()
        if weights is None:
            return None
        return {name: tuple(map(_decimal, values)) for name, values in zip(_TARGETS, weights, strict=True)}

    @research_arithmetic()
    def predict(self, score: Decimal, rise_dev: Decimal, profit_dev: Decimal) -> dict:
        """Produce adjustments for revise(), keeping the gross correction at zero."""
        inputs = score, rise_dev, profit_dev
        _require(all(_valid(value, -4, 4) for value in inputs), "Invalid score or probability deviation")
        weights = self._solution()
        adjustments = _ZERO
        if weights is not None:
            x, rise, profit = map(Fraction, inputs)
            # Make the prediction with exact coefficients before converting to Decimal.
            changes = (_decimal(a + b * x + c * z)
                       for (a, b, c), z in zip(weights, (rise, profit), strict=True))
            adjustments = (Decimal(0), *changes)
        return {"eligible": weights is not None, "sales": self.sales, "dates": self.dates,
                "adjustments": adjustments}
