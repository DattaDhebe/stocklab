"""Retrospective opening opportunities on a losing or flat, already settled swing hold."""

from fractions import Fraction

from .arithmetic import research_arithmetic
from .economics import _limited, _outcome_view, _sensitivity_bill
from .evidence import _day, _require
from .horizon_sale import _money, _Position, _validate
from .sale_integrity import verify_sale


def _opportunity(lot, day, payments):
    """Use the opening before any later intraday trigger, on the actual ex-date share basis."""
    bar = lot.view.series[lot.ticker][day]
    opening = Fraction(str(bar.open))
    if not lot.stop < opening < lot.target or bar.high == bar.low or lot.shares > bar.volume // 100:
        return None
    price = opening * (1 - Fraction(lot.terms.slip))
    if _limited(lot.view, lot.ticker, day, opening, price):
        return None
    billed = _money(price * lot.shares * Fraction(lot.terms.scale))
    fee = _sensitivity_bill(lot.terms, "sell", billed).total
    if fee > billed:
        return None
    clock = lot.view.evidence._source.calendar[day].opening
    income = sum(amount for receipt, amount in payments if receipt < clock)
    change = Fraction(billed) - Fraction(lot.buy)
    net = change - Fraction(lot.buy_fee) - Fraction(fee) + income
    return change > 0, net > 0


@research_arithmetic()
def opening_history(view, row, signal, period, terms, capital, levels, control):
    """Replay the original control without feeding any opening observations back into decisions."""
    _validate(view, row, signal, period, terms, capital, levels)
    view = _outcome_view(view, period[-1])
    _require(len(period) == 15 and terms.bps is not None and levels[0] >= Fraction(str(row["close"])) * Fraction(9, 10)
             and view.evidence.issuers.get(row["ticker"]) == row["issuer"]
             and isinstance(control, dict) and control.get("status") == "completed" and control.get("win") is False,
             "Expected a settled non-winning swing hold")
    end = _day(control.get("day"))
    _require(end in period, "Hold sale outside the swing forecast")
    lot = _Position(view, row, signal, period, terms, capital, levels,
                    retry_after_receipt="target_refusal_received_at" in control)
    payments = []
    previous = signal
    count = 0
    above_entry = above_break_even = False
    for day in period:
        first = day == period[0]
        retry = lot.result["target_trigger_day"] is not None
        paid = Fraction(lot.paid)
        result = lot.session(previous, day, first, day == period[-1])
        if day == end:
            _require(result == control, "Changed hold sale")
            verify_sale(lot, control, period)
        else:
            _require(result is None, "Hold ended before the recorded sale")
        # The terminal vintage can confirm later payments. Only cash already
        # receipted and reviewed at this opening can cover the proposed sale.
        if lot.paid > paid:
            action = next(a for a in view.evidence.actions[lot.ticker] if a["ex_date"] == day)
            payments.append((action.get("settlement_reviewed_at", action["settled_at"]), Fraction(lot.paid) - paid))
        refused = result is None and lot.result["target_trigger_day"] is not None
        if not (first or retry or refused):
            opportunity = _opportunity(lot, day, payments)
            if opportunity is not None:
                count += 1
                above_entry |= opportunity[0]
                above_break_even |= opportunity[1]
        if day == end:
            break
        previous = day
    return {"eligible_openings": count, "above_entry": above_entry, "above_break_even": above_break_even}
