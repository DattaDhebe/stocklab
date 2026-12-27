"""Value a hypothetical single sale after a bonus issue, without changing a holding."""

from decimal import Decimal
from fractions import Fraction

from .charges import ChargeSchedule
from .economics import _cash_arithmetic, _decimal, _lot, _sensitivity_bill, _Terms
from .evidence import _require
from .sale_labels import _amount, _plain


def _check_terms(terms):
    _require(isinstance(terms, _Terms) and type(terms.multiple) is int and terms.multiple in (1, 2),
             "Expected ordinary or doubled venue terms")
    _lot(terms.lot_size)
    _require(Decimal("1e-9") <= _amount(terms.scale) <= 10**9, "Invalid quote unit scale")
    rates = (terms.bps, terms.buy_tax_bps, terms.sell_tax_bps)
    _require(all(type(rate) in (int, float) and 0 <= rate <= 1000 for rate in rates), "Invalid venue rates")
    if terms.charges is not None:
        _require(not any(rates) and isinstance(terms.charges, ChargeSchedule)
                 and ChargeSchedule.compile(terms.charges.profile()) == terms.charges,
                 "Use one consistent itemized charge schedule")


@_cash_arithmetic()
def action_scenario(terms, *, quantity, lot_size, numerator, denominator, previous_close, close, high,
                    cash, control_cash, income):
    """Assume immediate delivery of extra units and an exit at the slipped session high.

    The cash balance already reflects the purchase. Income is settled cash
    still held in the position. A positive shortfall means the hypothetical
    balance would finish below the control.
    """
    _check_terms(terms)
    _require(type(quantity) is int and 0 < quantity <= 10**64, "Expected a positive whole-share holding")
    _lot(lot_size)
    ratio = 1 + Fraction(_lot(numerator), _lot(denominator))
    _require(all(type(p) in (int, float) and 1e-8 <= p <= 1e12 for p in (previous_close, close, high))
             and close <= high, "Expected raw closes and a session high at or above the close")
    balance = _amount(cash) + _amount(income)
    required = _amount(control_cash) - balance if control_cash is not None else None
    move = Fraction(_decimal(close)) / Fraction(_decimal(previous_close))
    raw, adjusted = 100 * (move - 1), 100 * (move * ratio - 1)
    shares = quantity * ratio
    result = {
        "status": "unavailable", "reason": None, "execution_verified": False, "credited": False,
        "raw_change_pct": float(raw), "raw_change_pct_exact": str(raw),
        "adjusted_change_pct": float(adjusted), "adjusted_change_pct_exact": str(adjusted),
        "conditional_quantity": shares.numerator if shares.denominator == 1 else None,
        "gross_proceeds": None, "slippage": None, "charges": None, "net_proceeds": None,
        "conditional_cash": None, "required_proceeds": _plain(required) if required is not None else None,
        "shortfall": None, "at_least_control": None,
    }
    if shares.denominator != 1:
        return dict(result, reason="fractional_shares")
    if quantity % lot_size or shares.numerator % lot_size:
        return dict(result, reason="lot_mismatch")

    gross = _amount(_decimal(high) * terms.scale * shares.numerator, positive=True)
    slippage = gross * terms.slip
    sale = gross - slippage
    # A prior-session purchase cannot consume today's invoice allowance.
    charges = _sensitivity_bill(terms, "sell", sale).total
    result.update(gross_proceeds=_plain(gross), slippage=_plain(slippage), charges=_plain(charges))
    net = sale - charges
    if net < 0:
        return dict(result, reason="negative_proceeds")
    result.update(status="conditional", net_proceeds=_plain(net), conditional_cash=_plain(balance + net))
    if required is not None:
        result.update(shortfall=_plain(required - net), at_least_control=net >= required)
    return result
