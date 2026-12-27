"""Two dated simple RSI readings and the optional extra historical residual slope."""

from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from sys import float_info

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_learning import PriorSales, _decimal, _finite


def _rsi(prices):
    # Sum exact differences before dividing. Constant windows have no RSI and
    # even a sequence of very large valid closes cannot overflow the total.
    gains = losses = Fraction(0)
    for a, b in pairwise(prices):
        if b > a:
            gains += b - a
        else:
            losses += a - b
    return 100 * gains / (gains + losses) if gains or losses else None


def feature(closes: list[float]) -> dict:
    """Compare 14-change simple RSI at the last close and five sessions earlier."""
    _require(isinstance(closes, (tuple, list))
             and all(type(x) in (int, float) and 0 < x <= float_info.max for x in closes[-20:]),
             "Expected positive finite close prices")
    prices = [Fraction(str(value)) for value in closes[-20:]]
    current = _rsi(prices[-15:]) if len(prices) >= 15 else None
    earlier = _rsi(prices[:15]) if len(prices) == 20 else None
    if len(prices) < 20:
        change, status = None, "unavailable"
    elif current is None or earlier is None:
        change, status = 0.0, "flat"
    else:
        change = float((current - earlier) / 50)
        status = "rising" if change > 0 else "fading" if change < 0 else "unchanged"
    return {"current": float(current) if current is not None else None,
            "earlier": float(earlier) if earlier is not None else None,
            "change": change, "status": status}


def _valid_change(z):
    return _finite(z) and -2 <= z <= 2


class RsiFit(PriorSales):
    """Extend the score fit using the same released rows, weights and original residuals."""

    def __init__(self):
        super().__init__()
        self._z = self._xz = self._zz = Fraction(0)
        self._zy = [Fraction(0)] * 3

    def add_batch(self, rows):
        """Append normalized RSI change to each (score, gross, rise, profit) error row."""
        rows = tuple(rows)
        _require(all(isinstance(row, tuple) and len(row) == 5 and _valid_change(row[-1]) for row in rows),
                 "Every released sale needs an RSI change")
        super().add_batch(row[:4] for row in rows)
        for row in rows:
            x, gross, rise, profit, z = map(Fraction, row)
            weight = z / len(rows)
            self._z += weight
            self._xz += weight * x
            self._zz += weight * z
            for i, error in enumerate((gross, rise, profit)):
                self._zy[i] += weight * error

    @research_arithmetic()
    def adjust(self, score: Decimal, change: Decimal) -> tuple:
        """Predict three errors jointly in the two inputs, separately for each outcome."""
        _require(self.sales >= 300 and self.dates >= 120, "Insufficient released sales or dates")
        _require(_finite(score) and -4 <= score <= 4 and _valid_change(change), "Invalid score or RSI change")
        x, z = Fraction(score), Fraction(change)
        # Multiply [1,x,z] by the inverse of the symmetric ridge matrix.
        # The first two rows/columns are the unchanged score-only fit.
        a, b, c = self.dates + 120, self._x, self._z
        d, e, f = self._xx + 25, self._xz, self._zz + 25
        aa, ab, ac = d * f - e * e, c * e - b * f, b * e - c * d
        bb, bc, cc = a * f - c * c, b * c - a * e, a * d - b * b
        det = a * aa + b * ab + c * ac
        intercept = aa + ab * x + ac * z
        slope = ab + bb * x + bc * z
        extra = ac + bc * x + cc * z
        return tuple(_decimal((intercept * y + slope * xy + extra * zy) / det)
                     for y, xy, zy in zip(self._y, self._xy, self._zy, strict=True))
