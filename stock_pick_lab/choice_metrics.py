"""Equal-date comparisons of two shortlists, uniform selection and staying in cash."""

from collections import Counter
from decimal import Decimal
from fractions import Fraction

from .choice_bounds import winner_bounds
from .horizon_account_metrics import _amount, _value

_ARMS = ("chosen", "reference", "uniform", "cash")


def _settlement(outcome):
    if outcome is None:
        return None
    if not isinstance(outcome, tuple) or len(outcome) != 2:
        raise ValueError("Expected net cash and sale direction or an unresolved outcome")
    net, rise = outcome
    if type(net) is Decimal:
        amount = _amount(net)
    elif type(net) in (int, float):
        _value(net)
        amount = Fraction(str(net))
    else:
        raise ValueError("Expected finite net cash")
    if type(rise) is not bool and not (rise is None and amount == 0):
        raise ValueError("Expected a boolean direction, or (0, None) for no fill")
    return amount


class ChoiceMetrics:
    """Add each decision date once, including dates with fewer than four candidates."""

    def __init__(self):
        self._dates = self._listings = self._changed = self._choices = self._complete = 0
        self._cash = Counter()
        self._winners = Counter()
        self._bounds = {}
        self._paired = Counter()
        self._indices = Fraction()
        self._matches = 0

    def add(self, pool: dict[str, tuple[float | Decimal, bool | None] | None],
            chosen: tuple[str, ...], reference: tuple[str, ...], *, benchmark=None) -> None:
        """Keep all eligible slots, including no-fills. Compare only dates with a choice."""
        if not isinstance(pool, dict) or any(not isinstance(side, tuple) or len(side) != min(3, len(pool))
                                             for side in (chosen, reference)):
            raise ValueError("Expected two full shortlists of up to three pool tickers")
        cash = {ticker: _settlement(outcome) for ticker, outcome in pool.items()}
        if benchmark is not None:
            _value(benchmark)
        winners = {ticker: None if amount is None else amount > 0 for ticker, amount in cash.items()}
        # Validate both lists before counting even a date with no alternatives.
        bounds = winner_bounds(winners, chosen, reference) if pool else None
        self._dates += 1
        self._listings += len(pool)
        self._changed += set(chosen) != set(reference)
        if len(pool) <= 3:
            return

        self._choices += 1
        for key, interval in bounds.items():
            totals = self._bounds.setdefault(key, [Fraction(), Fraction()])
            for index, value in enumerate(interval):
                totals[index] += Fraction(str(value))
        if None in winners.values():
            return

        # Uniform sampling without replacement has expected cash per slot
        # equal to the pool mean. Every date contributes exactly one mean.
        self._complete += 1
        if benchmark is not None:
            self._matches += 1
            self._indices += Fraction(str(benchmark))
        for name, tickers in (("chosen", chosen), ("reference", reference), ("uniform", pool)):
            mean = sum(cash[key] for key in tickers) / len(tickers)
            self._cash[name] += mean
            if benchmark is not None:
                self._paired[name] += mean
            self._winners[name] += Fraction(str(bounds[name][0]))

    def paired(self, slot_budget):
        """Use identical dates for each reserved slot and a full-window benchmark investment."""
        budget = Fraction(str(slot_budget))
        if budget <= 0:
            raise ValueError("Expected a positive slot budget")
        n = self._matches
        return {
            "dates": n, "missing_index": self._complete - n, "budget_per_slot": _value(budget),
            "mean_index_return_pct": _value(100 * self._indices / n) if n else None,
            "mean_excess_pp": {key: _value(100 * (self._paired[key] / budget - self._indices) / n)
                               if n else None for key in _ARMS},
        }

    def beats_controls(self) -> dict:
        """Compare exact per-date cash totals before rounding the displayed means."""
        return {"beats_" + key: self._cash["chosen"] > self._cash[key] if self._complete else None
                for key in ("reference", "uniform", "cash")}

    def report(self) -> dict:
        """Point estimates require a settled pool. Bounds use every choice date."""
        def means(totals):
            return {key: _value(Fraction(totals[key]) / self._complete) if self._complete else None
                    for key in _ARMS}

        return {
            "dates": self._dates, "listings": self._listings, "changed_dates": self._changed,
            "choice_dates": self._choices, "complete_dates": self._complete,
            "incomplete_dates": self._choices - self._complete,
            "mean_cash": means(self._cash), "winner_frequency": means(self._winners),
            "winner_bounds": {key: [_value(value / self._choices) for value in pair]
                              for key, pair in self._bounds.items()} if self._choices else None,
        }
