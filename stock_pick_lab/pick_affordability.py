"""Review independent closing-price scenarios without revising the original screen."""

from collections import Counter

from .economics import _decimal, _sensitivity_case

_REVIEW_LIMIT = 50


def _eligible(item):
    view = item["current"]
    return view["screen_status"] == "WATCH" and view["direction"] == "rise"


def _assess(levels, terms, order_size):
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
        target = close + _decimal(levels["reward_risk"]) * (close - _decimal(levels["stop_loss"]))
        plan = {"quantity": quantity, "stop": levels["stop_loss"], "reason": levels["reason"]}
        timings = (False, True) if "same_session" in scenarios else (False,)
        cases = [_sensitivity_case(terms, plan, close, target, same_session=same) for same in timings]
    for case in cases:
        if case["status"] != "illustration":
            return quantity, None, case["reason"]
    net = min(case["net_pnl"] for case in cases)
    positive = all(case["positive_after_costs"] is True for case in cases)
    return quantity, net, "reference_feasible" if positive else "nonpositive_at_target"


def select_affordable(matches, limit, terms, order_size, levels_for):
    """Keep original order, retaining full scenarios only for potential display rows."""
    eligible = sum(_eligible(item) for item in matches)
    contested = eligible > limit
    reviews, selected = [], []
    reasons = Counter()
    feasible = 0
    for rank, item in enumerate(matches, 1):
        ticker = item["ticker"]
        levels = levels_for(ticker) if _eligible(item) else None
        if levels is None:
            reason = "screen_rejected" if item["current"]["screen_status"] != "WATCH" else "not_rise"
            quantity, net = None, None
        else:
            quantity, net, reason = _assess(levels, terms, order_size)
        fits = reason == "reference_feasible"
        slot = None
        if fits:
            feasible += 1
            if len(selected) < limit and (contested or rank <= limit):
                selected.append(item)
                slot = len(selected)
            else:
                reason = "slot_limit"
        reasons[reason] += 1
        if rank <= _REVIEW_LIMIT or slot:
            review = {
                "ticker": ticker, "original_rank": rank, "slot": slot, "shown": slot is not None,
                "feasible": fits, "status": "WATCH" if fits else "NO_TRADE", "reason": reason,
                "entry_reference": levels["entry_reference"] if levels else None,
                "target": levels["target"] if levels else None,
                "max_independent_quantity": levels["quantity"] if levels else None,
                "quantity": quantity, "net_at_target": net,
            }
            if rank <= _REVIEW_LIMIT:
                reviews.append(review)
            if rank <= limit or slot:
                item["affordability"] = review
                item["current"]["levels"] = levels
    # Uncontested queries and screens with no viable alternatives still
    # explain the original rows. Display alone never gives a failed row a slot.
    shown = selected if contested and selected else matches[:limit]
    for item in shown:
        item["affordability"]["shown"] = True
    return shown, {
        "method": "reference-close-v1", "contested": contested,
        "reviewed": len(matches), "eligible": eligible, "feasible": feasible, "selected": len(selected),
        "reasons": dict(reasons), "reviews": reviews, "reviews_omitted": len(matches) - len(reviews),
        "shared_capital": False, "trading_authority": False,
    }
