"""Compare original closing orders, their opening dispositions and subsequent shared cash."""

from collections import Counter, defaultdict
from fractions import Fraction

from .economics import _GAP
from .evidence import _require
from .horizon_account_metrics import _value, sales_summary
from .quantity_metrics import _bridge, _sales
from .validation import _digest


def _key(day, row):
    return str(day), row["ticker"], row["issuer"]


class OpeningLedger:
    """Audit reservations without exposing future observations to the allocator."""

    def __init__(self, capped):
        self.capped = capped
        self.orders = {}

    def reserve(self, day, row, plan):
        key = _key(day, row)
        _require(key not in self.orders, "Duplicate opening reservation")
        self.orders[key] = {"close": row["close"], "reserved_quantity": plan["quantity"],
                            "reserved_cash": _value(plan["reserved"]), "stop_budget": _value(plan["planned_stop_loss"])}

    def observe(self, view, lot, result):
        key = _key(lot.signal, lot.row)
        order = self.orders.get(key)
        _require(order is not None and "opening" not in order, "Missing or repeated opening")
        day = view.as_of
        bar = view.series[lot.row["ticker"]][day]
        state = lot.position._lot
        expected = Fraction(str(order["close"]))
        qty = Fraction(order["reserved_quantity"])
        for action in view.actions_between(lot.row["ticker"], lot.signal, day):
            if action["kind"] == "split":
                ratio = Fraction(action["numerator"], action["denominator"])
                expected /= ratio
                qty *= ratio
            else:
                _require(action["kind"] == "dividend", "Unsupported opening action")
                expected -= Fraction(str(action["amount"]))
        raw = Fraction(str(bar.open))
        slipped = raw * (1 + Fraction(state.terms.slip))
        above = slipped > expected
        _require(state.entry_open == raw and expected == state.price and qty == state.fixed_quantity
                 and state.opening_cap is self.capped, "Changed opening reference or reservation")
        band = expected * Fraction(_GAP)
        reason = None
        if abs(raw - expected) > band:
            reason = "open_gap"
        elif abs(slipped - expected) > band:
            reason = "slipped_gap"
        elif max(raw, slipped) >= state.target:
            reason = "entry_at_target"
        elif raw <= state.stop or 10 * state.stop < 9 * slipped:
            reason = "entry_risk"
        elif qty > state.capacity:
            reason = "prior_volume"
        elif self.capped and above:
            reason = "above_signal_close"
        elif qty > bar.volume // 100:
            reason = "entry_capacity"
        if reason is None:
            _require(result["status"] in ("holding", "completed") and result["quantity"] == qty
                     and result["entry_day"] == str(day) and result["entry"] == float(slipped)
                     and Fraction(state.buy) == slipped * qty * Fraction(state.terms.scale),
                     "Opening purchase differs from the original reservation")
        else:
            _require(result["status"] == "unfilled" and result["reason"] == reason
                     and not result["quantity"] and not state.buy, "Unexpected opening refusal")
        order.update(opening_date=str(day), opening=bar.open, adjusted_close=_value(expected),
                     slipped_open=_value(slipped), above_cap=above, adjusted_quantity=int(qty), refusal=reason)

    def reconcile(self, book, sales):
        _require(len(book.trail) == book.considered and len(self.orders) == book.reserved
                 and set(sales) <= self.orders.keys() <= book.trail.keys(), "Missing opening disposition")
        refusals = Counter()
        for key, (state, reason, rank) in book.trail.items():
            _require(state in ("completed", "skipped", "unfilled")
                     and (key in sales) == (state == "completed")
                     and (key in self.orders) == (state != "skipped"), "Unsettled opening disposition")
            if state != "completed":
                refusals[reason] += 1
            if state == "skipped":
                continue
            order = self.orders[key]
            _require("opening" in order and order["refusal"] == (reason if state == "unfilled" else None),
                     "Opening disposition differs from purchase attempt")
            if state == "completed":
                sale = sales[key]
                _require(sale["entry_day"] == order["opening_date"] and sale["quantity"] == order["adjusted_quantity"]
                         and sale["entry"] == order["slipped_open"] and sale["rank"] == rank
                         and reason == sale["reason"], "Opening and sale do not match")
        _require(refusals == book.reasons and len(sales) + book.unfilled == book.reserved,
                 "Opening counts failed to reconcile")


def _by_reason(rows, absent, *, removed, stress=False):
    """Explain non-shared fills using the other account's original decision."""
    buckets = defaultdict(list)
    for key in rows:
        state, reason, rank = absent.trail[key]
        _require(state in ("skipped", "unfilled") and rank == rows[key]["rank"], "Missing refusal or changed rank")
        amount = rows[key]["repriced"][2] if stress and removed else Fraction(rows[key]["net_pnl"])
        buckets[reason].append(-amount if removed else amount)
    return {reason: {"count": len(values), "net_change": _value(sum(values))}
            for reason, values in sorted(buckets.items())}


def _explain(before, after, change, *, stress=False):
    base, actual = _sales(before), _sales(after)
    for book, sales in ((before, base), (after, actual)):
        book.openings.reconcile(book, sales)
    _require(before.trail.keys() == after.trail.keys()
             and all(before.trail[k][2] == after.trail[k][2] for k in before.trail),
             "Opening comparisons require identical ranked offers")
    removed = {k: base[k] for k in base.keys() - actual.keys()}
    added = {k: actual[k] for k in actual.keys() - base.keys()}
    change["removed_by_reason"] = _by_reason(removed, after, removed=True, stress=stress)
    change["added_by_reason"] = _by_reason(added, before, removed=False)
    return base, actual


def compare_openings(before, after, change, detail):
    if change is None:
        return None
    base, actual = _explain(before, after, change)
    above = [s for k, s in base.items() if before.openings.orders[k]["above_cap"]]
    change["above_cap"] = sales_summary(above)
    change["checks"]["no_lower_rise_rate"] = (
        sum(s["sale_rise"] for s in actual.values()) * len(base)
        >= sum(s["sale_rise"] for s in base.values()) * len(actual) if base and actual else None)
    rows = []
    for key in sorted(before.trail, key=lambda k: (k[0], before.trail[k][2])):
        row = dict(zip(("signal_date", "ticker", "issuer"), key, strict=True))
        row["rank"] = before.trail[key][2]
        for name, book, sales in (("refit", before, base), ("capped", after, actual)):
            status, reason, _ = book.trail[key]
            row[name] = {"status": status, "reason": reason, "order": book.openings.orders.get(key),
                         "net_pnl": _value(sales[key]["net_pnl"]) if key in sales else None}
        rows.append(row)
    rejected = after.reasons["above_signal_close"]
    return {"offers": len(rows), "digest": _digest(rows), "cap_refusals": rejected,
            "other_unfilled": after.unfilled - rejected, "details": rows[-detail:] if detail else [],
            "details_omitted": max(0, len(rows) - detail)}


def attach_refusals(pairs, scenarios):
    """Explain a change in costs separately from a change in entry policy."""
    grouped = defaultdict(dict)
    for pair, case in zip(pairs, scenarios, strict=True):
        key = tuple(case[k] for k in ("cohort", "horizon", "allocation", "stop", "review"))
        _require(case["costs"] not in grouped[key], "Duplicate cost case")
        grouped[key][case["costs"]] = pair.books["refit"], case
    for group in grouped.values():
        _require(group.keys() == {"normal", "doubled"}, "Unmatched opening stress cases")
        before, left = group["normal"]
        after, right = group["doubled"]
        change = None
        if left["refit"]["complete"] and right["refit"]["complete"]:
            change = _bridge(before, after)
            _explain(before, after, change, stress=True)
        left["refit_cost_stress"] = change
