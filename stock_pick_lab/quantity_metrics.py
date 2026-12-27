"""Cost attribution on identical closing-account fills, independent of later allocations."""

from dataclasses import replace
from fractions import Fraction

from .arithmetic import research_arithmetic
from .economics import _sensitivity_bill
from .evidence import _require
from .horizon_account_metrics import _value
from .horizon_sale import _money


@research_arithmetic()
def reprice(position, result, ordinary):
    """Double expenses on the same quantities and raw prices with the original settlement timing."""
    stressed = replace(ordinary, multiple=2)
    first, second = Fraction(ordinary.slip), Fraction(stressed.slip)
    raw_buy = Fraction(position.buy_gross) / (1 + first)
    raw_sale = Fraction(position.sale_gross) / (1 - first)
    # A capped target or intraday stop can be a recurring fraction. Recover
    # the exact adjusted trigger before rounding the stressed bill afresh.
    for level in (position._lot.stop, position._lot.target):
        candidate = level * result["exit_quantity"] * Fraction(ordinary.scale)
        if _money(candidate * (1 - first)) == position.sale_gross:
            raw_sale = candidate
            break
    buy, sale = _money(raw_buy * (1 + second)), _money(raw_sale * (1 - second))
    debit = _sensitivity_bill(stressed, "buy", buy).total
    same = result["entry_day"] == result["day"]
    exit_bill = (stressed.charges.sale_after_buy(buy, sale, 2) if same and stressed.charges
                 else _sensitivity_bill(stressed, "sell", sale))
    slip_effect = Fraction(sale) - Fraction(position.sale_gross) + Fraction(position.buy_gross) - Fraction(buy)
    fees = Fraction(debit) + Fraction(exit_bill.total)
    net = Fraction(sale) - Fraction(buy) + Fraction(position.distributions) - fees
    return slip_effect, fees, net, exit_bill.total > sale


def _sales(book):
    return {(s["signal_date"], s["ticker"], s["issuer"]): s for s in book.sales}


def _bridge(before, after):
    base, actual = _sales(before), _sales(after)
    shared = base.keys() & actual.keys()
    removed, added = base.keys() - shared, actual.keys() - shared
    ordinary_net = Fraction(before.cash) - Fraction(before.initial)
    doubled_net = Fraction(after.cash) - Fraction(after.initial)
    fee = slip = fixed = Fraction()
    above = 0
    for record in base.values():
        slip_change, new_fees, net, exceeded = record["repriced"]
        fee += Fraction(record["charges"]) - new_fees
        slip += slip_change
        fixed += net
        above += exceeded
    pieces = {
        "removed": -sum((base[k]["repriced"][2] for k in removed), Fraction()),
        "added": sum((Fraction(actual[k]["net_pnl"]) for k in added), Fraction()),
        "shared": sum((Fraction(actual[k]["net_pnl"]) - base[k]["repriced"][2] for k in shared), Fraction()),
    }
    remaining = sum(pieces.values())
    _require(ordinary_net + fee + slip == fixed and fixed + remaining == doubled_net,
             "Fixed-fill stress does not reconcile to both closing balances")
    return {
        "ordinary_net": _value(ordinary_net), "fee_effect": _value(fee), "slippage_effect": _value(slip),
        "fixed_net": _value(fixed), "remaining_effect": _value(remaining), "doubled_net": _value(doubled_net),
        "contributions": {k: _value(v) for k, v in pieces.items()},
        "shared": len(shared), "removed": len(removed), "added": len(added),
        "shared_changes": {key: sum(base[k][key] != actual[k][key] for k in shared)
                           for key in ("quantity", "entry_day", "exit_quantity", "day", "reason")},
        "fixed_sales_with_charges_above_proceeds": above,
    }


def attach_stress(pairs, scenarios):
    """Pair cost levels only within the same horizon, cohort, allocation, stop and review."""
    grouped = {}
    for pair, case in zip(pairs, scenarios, strict=True):
        key = tuple(case[k] for k in ("horizon", "cohort", "allocation", "stop", "review"))
        grouped.setdefault(key, {})[case["costs"]] = pair, case
    for group in grouped.values():
        ordinary, left = group["normal"]
        stress, right = group["doubled"]
        report = {}
        for name in ("refit", "quantity"):
            known = all(c[name]["complete"] and not c[name]["reasons"].get("quantity_unavailable")
                        for c in (left, right))
            report[name] = _bridge(ordinary.books[name], stress.books[name]) if known else None
        left["fixed_fill_stress"] = report
