"""Review independent closing-price scenarios without revising the original screen."""

import re
from collections import Counter

from .data import _identity
from .economics import _decimal, _sensitivity_case
from .evidence import _require
from .levels import _scenario_stop
from .validation import _digest

_REVIEW_LIMIT = 50


def _eligible(item):
    view = item["current"]
    return view["screen_status"] == "WATCH" and view["direction"] == "rise"


def _assess(levels, terms, order_size, market, row):
    """Use the same normal-cost target, checking both charge timings when relevant."""
    maximum = levels["quantity"]
    if not maximum:
        return maximum, None, levels["reason"]
    quantity = maximum if order_size is None else order_size
    if quantity % levels["assumptions"]["lot_size"]:
        return 0, None, "invalid_lot"
    if quantity > maximum:
        return 0, None, "size_limit"

    scenarios = levels["scenarios"]
    if quantity == maximum:
        cases = [scenarios["normal"]["bull"]]
        if "same_session" in scenarios:
            cases.append(scenarios["same_session"]["normal"]["bull"])
    else:
        # A smaller proposed quantity can lose money after a fixed charge.
        # Reprice the exact target before conversion to display units.
        close = _decimal(levels["entry_reference"])
        stop = _scenario_stop(market, row, market.sessions[-1], terms)
        target = close + _decimal(levels["reward_risk"]) * (close - stop)
        plan = {"quantity": quantity, "stop": stop, "reason": levels["reason"]}
        timings = (False, True) if "same_session" in scenarios else (False,)
        cases = [_sensitivity_case(terms, plan, close, target, same_session=same) for same in timings]
    for case in cases:
        if case["status"] != "illustration":
            return quantity, None, case["reason"]
    net = min(case["net_pnl"] for case in cases)
    positive = all(case["positive_after_costs"] is True for case in cases)
    return quantity, net, "reference_feasible" if positive else "nonpositive_at_target"


def requested_slots(values, limit, enabled):
    """Accept only bounded, unique references. The caller owns all shortlist state."""
    if values is None:
        return {}
    _require(enabled and type(values) is list and 1 <= len(values) <= limit,
             "Use --affordable-first and supply one --keep-slot per name up to the display limit")
    result = {}
    for ref in values:
        _require(type(ref) is str and len(ref) <= 118, "Invalid slot reference")
        ticker, _, digest = ref.partition("@")
        _require(ticker.count(":") == 1 and ticker == ticker.upper()
                 and re.fullmatch("[0-9a-f]{64}", digest), "Invalid slot reference")
        _identity(*ticker.split(":"))
        _require(ticker not in result, "Use one slot reference per ticker")
        result[ticker] = ref
    return result


def _canonical_plan(value):
    """Keep equivalent whole amounts stable between Python, CLI and MCP."""
    if isinstance(value, dict):
        return {key: _canonical_plan(v) for key, v in value.items()}
    if isinstance(value, list):
        return [_canonical_plan(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _reference(scope, item, levels):
    # Bind the displayed issuer and signals, including the report versions and
    # recorded forecasts. Ranks within this filtered list may move independently.
    if scope is None or not item["issuer"]:
        return None
    fields = {k: item.get(k) for k in ("ticker", "issuer", "previous", "feedback", "order_analysis")}
    current = {k: v for k, v in item["current"].items() if k != "levels"}
    return item["ticker"] + "@" + _digest(["pick-slot-v1", scope, fields, current, _canonical_plan(levels)])


def select_affordable(matches, limit, terms, order_size, levels_for, requested, scope, market, current):
    """Give unchanged names priority, then restore screen order within the chosen set."""
    eligible = sum(_eligible(item) for item in matches)
    contested = eligible > limit
    reviews, retained, ordinary = [], [], []
    checks = {key: {"ticker": key, "original_rank": None, "slot": None, "reason": "not_matched"}
              for key in requested}
    reasons = Counter()
    feasible = 0
    for rank, item in enumerate(matches, 1):
        ticker = item["ticker"]
        levels = levels_for(ticker) if _eligible(item) else None
        if levels is None:
            reason = "screen_rejected" if item["current"]["screen_status"] != "WATCH" else "not_rise"
            quantity, net = None, None
        else:
            quantity, net, reason = _assess(levels, terms, order_size, market, current[ticker][0])
        fits = reason == "reference_feasible"
        check = checks.get(ticker)
        if check is not None:
            check["original_rank"] = rank
            check["reason"] = "ineligible"
        candidate = False
        if fits:
            feasible += 1
            reason = "slot_limit"
            if check is not None:
                unchanged = requested[ticker] == _reference(scope, item, levels)
                check["reason"] = "retained" if unchanged else "changed"
            if check is not None and check["reason"] == "retained":
                retained.append(item)
                candidate = True
            elif len(ordinary) < limit and (contested or rank <= limit):
                ordinary.append(item)
                candidate = True
        reasons[reason] += 1
        if rank <= _REVIEW_LIMIT or candidate:
            review = {
                "ticker": ticker, "original_rank": rank, "slot": None, "shown": False,
                "feasible": fits, "status": "WATCH" if fits else "NO_TRADE", "reason": reason,
                "entry_reference": levels["entry_reference"] if levels else None,
                "target": levels["target"] if levels else None,
                "max_independent_quantity": levels["quantity"] if levels else None,
                "quantity": quantity, "net_at_target": net,
            }
            if rank <= _REVIEW_LIMIT:
                reviews.append(review)
            if rank <= limit or candidate:
                item["affordability"] = review
                item["current"]["levels"] = levels
    selected = ordinary[:limit - len(retained)] + retained
    selected.sort(key=lambda item: item["affordability"]["original_rank"])
    refs = {}
    for slot, item in enumerate(selected, 1):
        ticker = item["ticker"]
        item["affordability"].update(slot=slot, reason="reference_feasible")
        if ticker in checks and checks[ticker]["reason"] == "retained":
            checks[ticker]["slot"] = slot
        if ref := _reference(scope, item, item["current"]["levels"]):
            refs[ticker] = ref
    if selected:
        reasons["reference_feasible"] = len(selected)
        reasons["slot_limit"] -= len(selected)
        if not reasons["slot_limit"]:
            del reasons["slot_limit"]
    # Uncontested queries and screens with no viable alternatives still
    # explain the original rows. Display alone never gives a failed row a slot.
    moved = retained and retained[-1]["affordability"]["original_rank"] > limit
    shown = selected if (contested or moved) and selected else matches[:limit]
    for item in shown:
        item["affordability"]["shown"] = True
    return shown, {
        "method": "reference-close-v1", "contested": contested,
        "slot_refs": refs, "slot_checks": list(checks.values()),
        "reviewed": len(matches), "eligible": eligible, "feasible": feasible, "selected": len(selected),
        "reasons": dict(reasons), "reviews": reviews, "reviews_omitted": len(matches) - len(reviews),
        "shared_capital": False, "trading_authority": False,
    }
