"""Walk-forward corrections using only the prior sales supplied by the caller."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from sys import float_info

from .arithmetic import research_arithmetic

_ZERO = (Decimal(0),) * 3


def _probability(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Expected a probability from zero to one")
    return Decimal(str(value))


@research_arithmetic()
def score_feature(probability: float, prior: float) -> Decimal:
    """Center the original score on its prior, scale by ten and clip to [-4, 4]."""
    # Even the smallest positive float can change which side of a bound applies.
    with localcontext(prec=340):
        x = (_probability(probability) - _probability(prior)) * 10
    return min(Decimal(4), max(Decimal(-4), x))


def _finite(value):
    return type(value) is Decimal and value.is_finite()


def _decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / value.denominator


class PriorSales:
    """Each nonempty batch contributes one date of weight to every residual fit.

    Call predict before admitting any newly available dates. The caller controls
    chronology and supplies each signal date once. No individual rows are kept.
    """

    def __init__(self, *, scaled_return=False):
        # The optional leading target shares the design matrix and exact
        # release calendar. Keep the original three outputs in their order.
        if type(scaled_return) is not bool:
            raise ValueError("Expected an explicit scaled return flag")
        self._scaled = scaled_return
        self._targets = 4 if scaled_return else 3
        self.sales = self.dates = 0
        self._x = self._xx = Fraction(0)
        self._y = [Fraction(0)] * self._targets
        self._xy = [Fraction(0)] * self._targets

    def add_batch(self, rows):
        """Add feature, optional scaled error, gross, sale-rise and profit errors for one date."""
        # Exact rational sums preserve equal date weights even for thirds and
        # keep cancelling observations independent of their order within a date.
        n = 0
        sx = sxx = Fraction(0)
        sy, sxy = [Fraction(0)] * self._targets, [Fraction(0)] * self._targets
        for row in rows:
            if not isinstance(row, tuple) or len(row) != 1 + self._targets or not all(map(_finite, row)):
                raise ValueError("Expected a feature and finite Decimal errors for each target")
            x, *errors = map(Fraction, row)
            n += 1
            sx += x
            sxx += x * x
            for i, y in enumerate(errors):
                sy[i] += y
                sxy[i] += x * y
        if not n:
            return
        self.sales += n
        self.dates += 1
        self._x += sx / n
        self._xx += sxx / n
        for i in range(self._targets):
            self._y[i] += sy[i] / n
            self._xy[i] += sxy[i] / n

    @research_arithmetic()
    def predict(self, feature: Decimal) -> dict:
        """Return gross, sale-rise and profit adjustments in that order for both methods."""
        if not _finite(feature):
            raise ValueError("Expected a finite Decimal feature")
        eligible = self.sales >= 300 and self.dates >= 120
        offset = score = _ZERO
        if eligible:
            # The same penalized matrix [[a,b],[b,c]] serves every fit.
            # Both positive penalties keep the determinant positive even at constant x.
            x = Fraction(feature)
            a, b, c = self.dates + 120, self._x, self._xx + 25
            determinant = a * c - b * b
            weight_y, weight_xy = c - b * x, a * x - b
            offset = tuple(_decimal(y / a) for y in self._y)
            score = tuple(_decimal((weight_y * y + weight_xy * xy) / determinant)
                          for y, xy in zip(self._y, self._xy, strict=True))
        result = {"eligible": eligible, "sales": self.sales, "dates": self.dates,
                  "offset": offset[-3:], "score": score[-3:]}
        if self._scaled:
            result["scaled_return"] = score[0]
        return result


def _exact(forecast, key):
    raw = forecast.get(key + "_exact")
    displayed = forecast.get(key)
    _probability(displayed)
    if not isinstance(raw, str) or not raw:
        raise ValueError("Expected the exact frozen probability")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError("Invalid frozen probability") from None
    if not value.is_finite() or not 0 <= value <= 1 or float(value) != displayed:
        raise ValueError("Inconsistent frozen probability")
    return value


@research_arithmetic()
def revise(forecast: dict, adjustments: tuple[Decimal, Decimal, Decimal]) -> dict:
    """Apply corrections to one original scored horizon, retaining its original prior."""
    if (not isinstance(forecast, dict) or not isinstance(adjustments, tuple)
            or len(adjustments) != 3 or not all(map(_finite, adjustments))):
        raise ValueError("Expected a scored horizon and three Decimal adjustments")
    gross = forecast.get("expected_gross")
    if type(gross) not in (int, float) or not -1 <= gross <= float_info.max:
        raise ValueError("Expected a finite original gross forecast")
    prior = _probability(forecast.get("profit_prior"))
    gross_error, rise_error, profit_error = adjustments
    # Match horizon_model.estimate's precision and order of comparisons before
    # any conversion to display floats. Gross return is a signed projection.
    with localcontext(prec=1300):
        gross = Decimal(str(gross)) + gross_error
        sale = min(Decimal(1), max(Decimal(0), _exact(forecast, "sale_rise_probability") + rise_error))
        profit = min(Decimal(1), max(Decimal(0), _exact(forecast, "profit_probability") + profit_error))
    return {"gross": gross, "sale_rise": sale, "profit": profit, "judgment": judgment(sale, profit, prior)}


def judgment(sale: Decimal, profit: Decimal, prior: Decimal) -> str:
    """Apply the original confirmation rule before display rounding."""
    if profit > sale:
        return "profit_above_sale_rise"
    if profit <= prior:
        return "at_prior" if profit == prior else "below_prior"
    return "below_half" if sale < Decimal("0.5") else "kept"
