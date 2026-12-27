"""Pre-allocation overlap of the gross hurdle and the additional net probability test."""

from collections import Counter, defaultdict
from dataclasses import replace

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_allocation import _projected_gain
from .validation import _digest

_MAX = 2**31 - 1
_STATUSES = ("already_covered", "stricter", "ordinary_never", "stressed_never", "unsupported", "stepped_charges")


def minimum_lot(lot, passes):
    """Find neighboring valid lots for a monotone test. Zero shares cannot be proposed."""
    _require(type(lot) is int and 0 < lot <= _MAX, "Expected a whole lot size")

    def check(index):
        outcome = passes(index * lot)
        _require(type(outcome) is bool, "Expected a boolean cost decision")
        return outcome

    low, high = 0, _MAX // lot + 1
    while low + 1 < high:
        mid = (low + high) // 2
        if check(mid):
            high = mid
        else:
            low = mid
    first = high * lot if high * lot <= _MAX else None
    _require((not low or not check(low)) and (first is None or check(high)), "Inconsistent lot boundary")
    return {"last_failing": low * lot if low else None, "first_passing": first}


@research_arithmetic()
def boundaries(pools, name, day, row, ordinary, gross, rise, prior):
    """Describe the price-only tests. Never increase a budget or suggest sizing to a threshold."""
    lot = row.get("lot_size", ordinary.lot_size)
    schedule = ordinary.charges
    result = {"ordinary": None, "stressed": None, "lot_size": lot}
    if ordinary.bps is None or rise is None or gross is None:
        return dict(result, status="unsupported")
    if schedule and any(r.rate for r in schedule.buy + schedule.sell + schedule.session):
        # A rounded fee increment can turn a profitable size back into a loss.
        # Individual proposals are still checked in both accounts.
        return dict(result, status="stepped_charges")
    stressed = replace(ordinary, multiple=2)
    offer = {"close": row["close"], "expected_gross": gross}
    result["ordinary"] = minimum_lot(lot, lambda q: _projected_gain(ordinary, offer, q) > 0)
    threshold = result["ordinary"]["first_passing"]
    if threshold is None:
        return dict(result, status="ordinary_never")
    if pools.estimate(name, day, row["close"], lot, stressed, rise).probability is None:
        return dict(result, status="unsupported")

    def passed(q):
        p = pools.estimate(name, day, row["close"], q, stressed, rise).probability
        _require(p is not None, "Order estimate disappeared within the same frozen pool")
        return p > prior

    result["stressed"] = minimum_lot(lot, passed)
    limit = result["stressed"]["first_passing"]
    status = "stressed_never" if limit is None else "stricter" if limit > threshold else "already_covered"
    return dict(result, status=status)


def summarize(cuts, limit):
    """Include every confirmed original offer, independent of the later portfolio or detail limit."""
    result = {}
    for name in ("swing", "positional"):
        years = defaultdict(Counter)
        examples = []
        for (horizon, day, ticker), data in sorted(cuts.items()):
            if horizon == name:
                years[day[:4]][data["status"]] += 1
                examples.append({"signal_date": day, "ticker": ticker, **data})
        counts = sum(years.values(), Counter())
        result[name] = {
            "confirmed": len(examples), "states": {k: counts[k] for k in _STATUSES},
            "by_signal_year": {y: {k: c[k] for k in _STATUSES} for y, c in years.items()},
            "details": examples[-limit:] if limit else [], "digest": _digest(examples),
        }
    return result
