"""Classify a single simulated sale from exact local-currency amounts."""

import re
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from math import isfinite

from .arithmetic import research_arithmetic

_LIMIT = Decimal("1e64")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def _amount(value, *, positive=False):
    if (type(value) is not Decimal or not value.is_finite() or not 0 <= value <= _LIMIT
            or positive and not value or not -512 <= value.as_tuple().exponent <= 64):
        raise ValueError("Expected a bounded local amount with up to 512 decimal places")
    return value


def _plain(value):
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _label(net, debit):
    result = "win" if net > 0 else "loss" if net < 0 else "breakeven"
    try:
        pct = float(100 * Fraction(net) / Fraction(debit))
    except OverflowError:
        raise ValueError("Sale return outside display range") from None
    if not isfinite(pct) or (pct == 0 and net):
        raise ValueError("Sale return outside display range")
    return {"result": result, "net_pnl": _plain(net), "net_return_pct": pct}


@research_arithmetic()
def sale_labels(*, buy_gross: Decimal, sell_gross: Decimal, buy_cost: Decimal, sell_cost: Decimal,
                settled_income: Decimal | None) -> dict:
    """Use scaled totals before fees, including any share-count change on sale.

    Both net returns use the original debit including the buy fee. Supply zero
    for known no income, or None to withhold the economic result until settlement.
    """
    _amount(buy_gross, positive=True)
    _amount(sell_gross, positive=True)
    _amount(buy_cost)
    if _amount(sell_cost) > sell_gross:
        raise ValueError("Sale costs exceed proceeds")
    # At most 65 integer and 512 fractional digits per amount, plus carries.
    with localcontext(prec=600):
        gross = sell_gross - buy_gross
        costs = buy_cost + sell_cost
        debit = buy_gross + buy_cost
        net = gross - costs
        income = None if settled_income is None else _amount(settled_income)
        return {
            "version": 1, "price_rise": gross > 0, "gross_price_pnl": _plain(gross),
            "charges": _plain(costs), "settled_income": _plain(income) if income is not None else None,
            "price": _label(net, debit),
            "economic": _label(net + income, debit) if income is not None else None,
        }


def _reported(text):
    if type(text) is not str or len(text) > 640 or not _NUMBER.fullmatch(text):
        raise ValueError("Expected a signed decimal receipt amount")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError("Invalid decimal receipt") from None
    if not -512 <= value.as_tuple().exponent <= 64 or value.adjusted() > 64:
        raise ValueError("Receipt amount outside supported range")
    return value


def _same(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_same(actual[k], v) for k, v in expected.items())
    return actual == expected


@research_arithmetic()
def reconcile_price(labels: dict, reported: str, *, buy_price: Decimal, sell_price: Decimal,
                    quantity: int, scale: Decimal, buy_cost: Decimal, sell_cost: Decimal) -> str:
    """Check one equal-quantity buy and sale against a recorded price-only net amount.

    Reconcile separate orders individually. The sole legacy exception requires
    a changed sign, including flat, and an exact match to the decimal spelling
    of the binary64 calculation below. The exact labels remain authoritative.
    """
    if not isinstance(labels, dict) or type(quantity) is not int or not 1 <= quantity < 2**53:
        raise ValueError("Expected sale labels and a positive exact share count")
    claim = _reported(reported)
    income = labels.get("settled_income")
    for value in (buy_price, sell_price, scale):
        _amount(value, positive=True)
    # Two bounded factors and a share count require at most 1170 digits.
    with localcontext(prec=1200):
        expected = sale_labels(buy_gross=buy_price * quantity * scale,
                               sell_gross=sell_price * quantity * scale,
                               buy_cost=buy_cost, sell_cost=sell_cost,
                               settled_income=_reported(income) if income is not None else None)
    if not _same(labels, expected):
        raise ValueError("Sale labels differ from the supplied amounts")
    exact = Decimal(expected["price"]["net_pnl"])
    if claim == exact:
        return "exact"
    if (claim > 0) != (exact > 0) or (claim < 0) != (exact < 0):
        if any(v and not float(v) for v in (buy_price, sell_price, scale, buy_cost, sell_cost)):
            raise ValueError("Legacy receipt inputs outside binary64 range")
        legacy = (float(sell_price) - float(buy_price)) * quantity * float(scale)
        legacy = legacy - float(buy_cost) - float(sell_cost)
        if claim == Decimal(str(legacy)):
            return "legacy_binary64"
    raise ValueError("Reported price P&L does not reconcile")
