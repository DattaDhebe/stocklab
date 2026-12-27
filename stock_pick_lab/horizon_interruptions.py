"""Audit independently resolved sales strictly before a broken observation window."""

from datetime import date

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_coverage import coverage
from .horizon_sale import _simulate, _validate

_COSTS = ("normal", "doubled")


def _isolate(view, row, signal, period, audit):
    """Separate a later assignment only when the original listing explicitly ended."""
    if audit["reason"] == "ambiguous_listing":
        ends = [end for ticker, issuer, _, start, end, eligible, *_ in view.evidence._listings
                if ticker == row["ticker"] and issuer == row["issuer"] and eligible
                and start <= signal <= end < period[-1]]
        if len(ends) == 1:
            # This projection keeps all competing claims through the original
            # interval, including withdrawals delivered by the maturity clock.
            view = view._outcome_market(ends[0])
            audit = coverage(view, row, signal, period)
    return view, audit


def _boundary(evidence, ticker, period, gap):
    """Stop before a required claim first available after the last intact decision."""
    count = period.index(gap)
    if not count:
        return gap, None
    cutoff = evidence._source.calendar[period[count - 1]].decision
    receipts = evidence.received.get(ticker, {})
    dividends = {a["ex_date"]: a for a in evidence.actions.get(ticker, ())
                 if a["kind"] == "dividend" and period[0] < a["ex_date"] < gap and a["settled"]}
    for day in period[:count]:
        if day not in receipts or receipts[day] > cutoff:
            return day, "late_price_receipt"
        if evidence._inventory[day] > cutoff:
            return day, "late_action_review"
        if day in dividends:
            action = dividends[day]
            if action.get("settlement_reviewed_at", action["settled_at"]) > cutoff:
                return day, "late_dividend_receipt"
    return gap, None


@research_arithmetic()
def interrupt(view, row, signal, period, terms, capital, levels, original, *, retry_after_receipt=False) -> dict:
    """Replay the usable prefix without turning its last close into a time exit.

    The terminal vintage determines the first coverage gap. An earlier missing
    receipt can block execution, but never changes that coverage audit. Both
    cost cases retain the original maturity date for any recovered label.
    """
    _require(isinstance(terms, dict) and set(terms) == set(_COSTS), "Supply both sale cost cases")
    for multiple, name in enumerate(_COSTS, 1):
        _validate(view, row, signal, period, terms[name], capital, levels)
        _require(terms[name].multiple == multiple, "Mismatched sale cost case")
    _require(view.as_of == period[-1] and view.evidence.cutoff == view.evidence.standard_decision,
             "Expected the scheduled terminal decision vintage")
    audit = coverage(view, row, signal, period)
    _require(not audit["complete"] and isinstance(original, dict) and original.get("coverage") == audit,
             "Expected the original incomplete coverage audit")
    view, audit = _isolate(view, row, signal, period, audit)
    boundary = _boundary(view.evidence, row["ticker"], period, date.fromisoformat(audit["first_gap"]))
    result = {"first_gap": audit["first_gap"], "reason": audit["reason"]}
    for name in _COSTS:
        result[name] = _simulate(view, row, signal, period, terms[name], capital, levels, interrupt_at=boundary,
                                 retry_after_receipt=retry_after_receipt)
    return result
