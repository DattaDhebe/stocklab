"""Explain differences between two closed simulations of the same dated proposals."""

from collections import Counter, deque
from decimal import Decimal
from hashlib import sha256

from .data import _identity
from .economics import _cash_arithmetic
from .evidence import _day, _label, _require
from .horizon_account import Account
from .horizon_account_metrics import compare_sales, sales_summary
from .omission_metrics import _closed, _resize
from .sale_labels import _plain
from .snapshot import _encode

_STATUS = ("allowed", "refused", "unavailable")
_VETO = {"refused": "market_refused", "unavailable": "market_unavailable"}
_TERMS = ("initial", "terms", "allocation", "adverse", "notices", "selection", "confirmation",
          "capped", "_return_method", "last", "days")


def _audit(original, filtered, decisions):
    """Account for every proposal after earlier selection and announcement checks."""
    _require(original.trail.keys() == filtered.trail.keys(), "Market filter changed the original proposal set")
    earlier = {"issuer_notice", original.selection + "_rejection"}
    if original.confirmation:
        earlier.add("confirmation_veto" if original.confirmation == "score" else original.confirmation + "_veto")
    dates, reasons, counts = {}, Counter(), Counter()
    venue = None
    for key, event in original.trail.items():
        signal, ticker, issuer = key
        _require(ticker.count(":") == 1, "Expected a qualified proposal ticker")
        exchange, symbol = _identity(*ticker.split(":"))
        _require(exchange != "INDEX" and venue in (None, exchange) and ticker == f"{exchange}:{symbol}",
                 "Use canonical proposal tickers on one exchange")
        venue = exchange
        _label(issuer)
        other = filtered.trail[key]
        _require(event[2] == other[2] and not event[1].startswith(("market_", "omitted_"))
                 and not other[1].startswith("omitted_"), "Unexpected rank or competing filter")
        if event[1] in earlier or other[1] in earlier:
            _require(event == other and key not in decisions, "Market check changed an earlier veto")
            continue
        record = decisions.get(key)
        _require(type(record) is dict and record.keys() == {"status", "rank", "as_of", "reasons"}
                 and type(record["rank"]) is int and record["rank"] == event[2]
                 and type(record["as_of"]) is str and record["status"] in _STATUS,
                 "Missing or invalid market decision")
        status, codes, observed = record["status"], record["reasons"], record["as_of"]
        _require(type(codes) is list and all(type(c) is str and c.strip() for c in codes)
                 and len(set(codes)) == len(codes) and bool(codes) == (status != "allowed")
                 and _day(observed) <= _day(signal), "Invalid market reasons or decision clock")
        observation = observed, status, sorted(codes)
        _require(dates.setdefault(signal, observation) == observation, "Different market checks for one signal")
        if status == "allowed":
            _require(other[1] not in _VETO.values(), "Unexplained market rejection")
        else:
            _require(other[:2] == ("skipped", _VETO[status]), "Market rejection did not prevent a proposal")
        counts[status] += 1
        reasons.update(codes)
    _require(counts.total() == len(decisions), "Extra market decision outside the original proposals")

    # The caller pins the exact venue calendar. Even without that calendar a
    # prior observation cannot predate another known intervening session.
    previous = first = None
    timings = set()
    for signal in sorted({k[0] for k in original.trail}):
        if signal in dates:
            observed, status, _ = dates[signal]
            timings.add(observed == signal)
            _require(len(timings) == 1 and (previous is None or previous <= observed),
                     "Mixed market timing or a stale observation")
            if first is None and status != "allowed":
                first = signal
        previous = signal
    for key, event in original.trail.items():
        if first is None or key[0] < first:
            _require(event == filtered.trail[key], "A funded disposition changed before the first market veto")
    return first, {"total": len(decisions), **{s: counts[s] for s in _STATUS},
                   "reasons": dict(sorted(reasons.items()))}


def _changes(before, after, old_moves, new_moves, decisions, first):
    groups = {name: set() for name in ("refused", "unavailable", "displaced", "added", "resized", "unchanged")}
    for key in before.keys() - after.keys():
        status = decisions[key]["status"]
        groups[status if status != "allowed" else "displaced"].add(key)
    groups["added"] = after.keys() - before.keys()
    for key in before.keys() & after.keys():
        old, new = before[key], after[key]
        _require((old["entry_day"], old["entry"]) == (new["entry_day"], new["entry"]),
                 "Changed opening on a shared purchase")
        if old["quantity"] == new["quantity"]:
            _require(old == new and old_moves[key] == new_moves[key], "Changed sale for an unchanged purchase")
            groups["unchanged"].add(key)
        else:
            _require(first is not None and key[0] >= first, "Purchase resized before the first market veto")
            _resize(old, new)
            groups["resized"].add(key)
    return groups


def _cash(original, filtered, before, after, groups):
    """Keep the signs of economic effects distinct from the results of omitted trades."""
    def total(sales, keys, field="net_pnl"):
        return sum((sales[k][field] for k in keys), Decimal(0))

    effects = {k + "_effect": -total(before, groups[k]) for k in ("refused", "unavailable", "displaced")}
    effects["added_effect"] = total(after, groups["added"])
    effects["resized_effect"] = total(after, groups["resized"]) - total(before, groups["resized"])
    indirect = effects["displaced_effect"] + effects["added_effect"] + effects["resized_effect"]
    change = filtered.cash - original.cash
    fees = total(after, after, "charges") - total(before, before, "charges")
    gross = total(after, after, "gross_pnl") - total(before, before, "gross_pnl")
    _require(sum(effects.values()) == change and gross - fees == change, "Unreconciled market cash changes")
    return {k: _plain(v) for k, v in {
        "original_net": original.cash - original.initial, "filtered_net": filtered.cash - filtered.initial,
        "net_change": change, "charges_change": fees, "gross_change": gross, **effects, "indirect_effect": indirect,
    }.items()}


def _concentration(before, after, cash):
    """Subtract the largest signed group change without reallocating any purchases."""
    report = {"retrospective": True, "fixed_quantities": True}
    total = Decimal(cash["net_change"])
    for field, key in (("signal_year", lambda k: k[0][:4]), ("signal_date", lambda k: k[0]),
                       ("issuer", lambda k: k[2])):
        counts, nets = [], []
        for arm, sales in (("original", before), ("filtered", after)):
            count, net = Counter(), {}
            for proposal, sale in sales.items():
                label = key(proposal)
                count[label] += 1
                net[label] = net.get(label, Decimal(0)) + sale["net_pnl"]
            _require(count.total() == len(sales) and sum(net.values()) == Decimal(cash[arm + "_net"]),
                     "Unreconciled market group sales")
            counts.append(count)
            nets.append(net)
        old, new = nets
        changes = {k: new.get(k, Decimal(0)) - old.get(k, Decimal(0)) for k in old.keys() | new.keys()}
        _require(sum(changes.values()) == total, "Unreconciled market group changes")
        largest = remaining = None
        if changes:
            winner = min(changes, key=lambda k: (-changes[k], k))
            largest = {"key": winner, "original_sales": counts[0][winner], "filtered_sales": counts[1][winner],
                       "original_net": _plain(old.get(winner, Decimal(0))),
                       "filtered_net": _plain(new.get(winner, Decimal(0))), "net_change": _plain(changes[winner])}
            remaining = _plain(total - changes[winner])
        report[field] = {"groups": len(changes), "positive": sum(x > 0 for x in changes.values()),
                         "negative": sum(x < 0 for x in changes.values()), "flat": sum(x == 0 for x in changes.values()),
                         "largest": largest, "remaining_net_change": remaining}
    return report


def _details(original, filtered, before, after, decisions, groups, limit):
    def disposition(event, sale):
        out = {"status": event[0], "reason": event[1]}
        if sale is not None:
            out.update({k: sale[k] for k in ("entry_day", "day", "quantity", "sale_rise")})
            out.update(net_pnl=_plain(sale["net_pnl"]), charges=_plain(sale["charges"]))
        return out

    digest = sha256()
    details = deque(maxlen=limit)
    for key in sorted(decisions, key=lambda k: (k[0], decisions[k]["rank"])):
        event = {"signal_date": key[0], "ticker": key[1], "issuer": key[2], **decisions[key],
                 "reasons": decisions[key]["reasons"].copy(),
                 "effect": next((name for name, keys in groups.items() if key in keys), "not_purchased"),
                 "original": disposition(original.trail[key], before.get(key)),
                 "filtered": disposition(filtered.trail[key], after.get(key))}
        digest.update(_encode(event) + b"\n")
        details.append(event)
    return {"digest": digest.hexdigest(), "details": list(details)}


@_cash_arithmetic()
def attribute(original, filtered, decisions, limit):
    """Explain filtered minus original closed cash, retaining unpurchased proposals."""
    _require(type(limit) is int and 0 <= limit <= 100 and isinstance(decisions, dict),
             "Expected market decisions and a detail limit from 0 to 100")
    _require(isinstance(original, Account) and isinstance(filtered, Account)
             and all(getattr(original, k) == getattr(filtered, k) for k in _TERMS),
             "Use comparable funded accounts on the same schedule")
    before, old_moves = _closed(original)
    after, new_moves = _closed(filtered)
    _require(all("exit_quantity" in row for sales in (before, after) for row in sales.values()),
             "Missing final share count for a funded sale")
    first, counts = _audit(original, filtered, decisions)
    groups = _changes(before, after, old_moves, new_moves, decisions, first)
    if len(before) == len(after) == len(groups["unchanged"]):
        _require((original.peak, original.drawdown) == (filtered.peak, filtered.drawdown),
                 "Closing risk changed without a changed purchase")
    comparison = compare_sales(original.sales, filtered.sales)
    comparison["filtered"] = comparison.pop("confirmed")
    for name in ("refused", "unavailable", "displaced"):
        comparison[name] = sales_summary([before[key] for key in sorted(groups[name])])
    cash = _cash(original, filtered, before, after, groups)
    return {**comparison, "reconciled": True, "decisions": counts,
            "drawdown_change_pp": float(100 * (filtered.drawdown - original.drawdown)),
            "cash": cash, "concentration": _concentration(before, after, cash),
            **_details(original, filtered, before, after, decisions, groups, limit)}
