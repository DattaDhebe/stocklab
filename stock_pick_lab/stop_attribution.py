"""Reconcile two independently funded stop-study accounts through their last common mark."""

from collections import defaultdict
from decimal import Decimal

from .arithmetic import research_arithmetic
from .economics import _check_fill, _common_horizon, _Portfolio
from .evidence import _require
from .funding import _reconcile_windows
from .profit_metrics import _read, _value

_ZERO = Decimal(0)


def _ledger(account, sales, windows, venues):
    observed = _read(sales, venues)
    _reconcile_windows(account, sales)
    periods = {mark.signal: mark.sessions for mark in account.marks}
    for signal, _, fill, _ in sales:
        _check_fill(fill, signal, period=periods[signal])
    included = {mark.signal for mark in account.marks[:windows]}
    return {key: sale for key, sale in observed.items() if key[0] in included}


def _component(keys, before, after):
    result = {"count": len(keys)}
    nets, gross = [], []
    for name, ledger in (("baseline", before), ("alternative", after)):
        rows = [ledger[key] for key in keys if key in ledger]
        net = sum((row.profit for row in rows), _ZERO)
        total = sum((row.gross for row in rows), _ZERO) if all(row.gross is not None for row in rows) else None
        nets.append(net)
        gross.append(total)
        result[name + "_net"] = _value(net)
        result[name + "_gross"] = _value(total) if total is not None else None
        result[name + "_costs"] = _value(total - net) if total is not None else None
    difference = nets[1] - nets[0]
    change = gross[1] - gross[0] if None not in gross else None
    result.update(net_effect=_value(difference),
                  gross_effect=_value(change) if change is not None else None,
                  cost_effect=_value(difference - change) if change is not None else None)
    return result, difference, change


def _execution(sale):
    return sale.entry, sale.exit, sale.day, sale.reason, sale.rose


def _bridge(before, after, cash_difference):
    keys = sorted(before.keys() | after.keys())
    shared = sorted(before.keys() & after.keys())
    report, net, _ = _component(keys, before, after)
    report["shared"], common, gross = _component(shared, before, after)
    report["omitted"], removed, _ = _component(sorted(before.keys() - after.keys()), before, after)
    report["added"], added, _ = _component(sorted(after.keys() - before.keys()), before, after)
    _require(common + removed + added == net == cash_difference,
             "Sale attribution does not reconcile with the common account marks")

    # Forecasts may differ even when nothing about the funded trade changed.
    # Assign gross to resizing only when the per-share economics agree exactly.
    resized = proportional = changed = 0
    quantity = _ZERO
    effects = defaultdict(Decimal)
    first_signal = first_sale = None
    for day, ticker, issuer in keys:
        key = day, ticker, issuer
        old, new = before.get(key), after.get(key)
        effects[ticker, issuer] += (new.profit if new else _ZERO) - (old.profit if old else _ZERO)
        if old and new:
            same = _execution(old) == _execution(new)
            if old.quantity != new.quantity:
                resized += 1
                if (same and old.gross is not None and new.gross is not None
                        and old.gross * new.quantity == new.gross * old.quantity):
                    proportional += 1
                    quantity += new.gross - old.gross
            elif (same and old.profit == new.profit
                  and (old.gross is None or new.gross is None or old.gross == new.gross)):
                continue
            changed += 1
        first_signal = first_signal or day
        sale = min(row.day for row in (old, new) if row is not None)
        first_sale = min(first_sale, sale) if first_sale else sale

    report["shared"].update(changed=changed, resized=resized, proportional_resizes=proportional,
                            quantity_effect=_value(quantity) if gross is not None else None,
                            other_gross_effect=_value(gross - quantity) if gross is not None else None)
    # Removing an observed contribution leaves all other fills and sizes unchanged.
    best = min((key for key in effects if effects[key] > 0), key=lambda k: (-effects[k], k), default=None)
    report.update(first_changed_signal=first_signal.isoformat() if first_signal else None,
                  first_changed_sale=first_sale.isoformat() if first_sale else None,
                  strongest_listing={"ticker": best[0], "issuer": best[1],
                                     "net_effect": _value(effects[best])} if best else None,
                  net_excluding_strongest_listing=_value(net - effects[best]) if best else None)
    return report


@research_arithmetic()
def attribute_accounts(baseline: _Portfolio, alternative: _Portfolio, baseline_sales, alternative_sales) -> dict:
    """Match completed simulations by original signal, listing and issuer, independent of model scores."""
    horizon = _common_horizon(baseline, alternative, ("baseline", "alternative"))
    count = horizon["common_windows"]
    venues = set()
    before = _ledger(baseline, baseline_sales, count, venues)
    after = _ledger(alternative, alternative_sales, count, venues)
    bridge = None
    if count:
        difference = alternative.marks[count - 1].cash - baseline.marks[count - 1].cash
        bridge = _bridge(before, after, difference)
    return {
        **{k: horizon[k] for k in ("status", "common_windows", "excluded_windows", "last_common_end",
                                    "common_net_difference", "full_net_difference")},
        "bridge": bridge,
        "scope": "Alternative minus baseline through the last common mark. Gross includes slippage and "
                 "distributions. Lower explicit costs contribute positively. Quantity effect covers only "
                 "proportional changes at identical execution terms. Exclusion subtracts the largest positive "
                 "measured listing contribution to the difference without rerunning any allocation.",
    }
