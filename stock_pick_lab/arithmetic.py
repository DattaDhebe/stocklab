"""Fixed local arithmetic for economic research, independent of the host agent."""

from contextlib import contextmanager
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)


@contextmanager
def research_arithmetic():
    """Keep rounding, traps and flags local to one calculation, including on failure."""
    # localcontext() with no argument would inherit a notebook's precision and traps.
    arithmetic = Context(prec=80, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
                         capitals=1, clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow])
    with localcontext(arithmetic):
        yield
