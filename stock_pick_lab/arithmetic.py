"""Fixed local arithmetic for economic research, independent of the host agent."""

from contextlib import contextmanager
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from math import isfinite


def checked_float(text: str) -> float:
    """Reject a numeric token if conversion changes the published decimal value."""
    if len(text) <= 128:
        result = float(text)
        try:
            if isfinite(result) and Decimal(str(result)) == Decimal(text):
                return result
        except InvalidOperation:
            pass
    raise ValueError("Number loses precision or exceeds the supported range")


@contextmanager
def research_arithmetic():
    """Keep rounding, traps and flags local to one calculation, including on failure."""
    # localcontext() with no argument would inherit a notebook's precision and traps.
    arithmetic = Context(prec=80, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
                         capitals=1, clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow])
    with localcontext(arithmetic):
        yield
