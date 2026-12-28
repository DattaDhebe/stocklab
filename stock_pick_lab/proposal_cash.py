"""Realized account cash over a fixed shortlist, alongside conditional averages."""

from .evidence import _require
from .horizon_account_metrics import _amount, _value
from .slot_screen import LISTS


def _side(book, state, ranks, dates):
    # An interrupted account may never have reached the last planned ranks.
    if not state["complete"]:
        return None, None
    _require(ranks == book.considered
             and book.reserved == book.unfilled + len(book.sales) and 0 <= book.reserved <= ranks,
             "Completed account differs from frozen ranks")
    if state["reasons"].get("quantity_unavailable"):
        return None, None
    # The account already reconciled its sales with ending cash. Divide before
    # converting to the display precision, even for very small gains and losses.
    net = _amount(book.cash) - _amount(book.initial)
    return {
        "reserved": book.reserved, "skipped": ranks - book.reserved,
        "unfilled": book.unfilled, "completed": len(book.sales), "net": _value(net),
        "per_rank": _value(net / ranks) if ranks else None,
        "per_order": _value(net / book.reserved) if book.reserved else None,
        "per_sale": _value(net / len(book.sales)) if book.sales else None,
        "per_date": _value(net / dates),
    }, net


def proposal_cash(pairs, scenarios, offers):
    """Match cost runs by settings, independently of which orders they filled."""
    groups = {}
    for pair, case in zip(pairs, scenarios, strict=True):
        settings = dict(pair.settings, due=case["due"])
        costs = settings.pop("costs")
        sides = groups.setdefault(tuple(settings.items()), {})
        _require(costs not in sides, "Duplicate funded cost scenario")
        sides[costs] = pair, case

    rows = []
    for key, sides in groups.items():
        settings = dict(key)
        normal, a = sides["normal"]
        doubled, b = sides["doubled"]
        dates = settings["planned_dates"]
        _require(normal.indexes == doubled.indexes and len(normal.indexes) == dates > 0
                 and normal.books.keys() == doubled.books.keys(), "Different funded schedules")
        batches = offers[settings["horizon"]]
        # A recorded empty list is evidence of zero proposals. Missing
        # reservations or dates outside the recorded calendar are unknown.
        ranks = (sum(len(batches[i]) for i in normal.indexes)
                 if all(batches.get(i) is not None for i in normal.indexes) else None)
        accounts = {}
        for name, book in normal.books.items():
            if name in LISTS[1:]:
                # These accounts replace the original shortlist before sizing.
                continue
            ordinary, base = _side(book, a[name], ranks, dates)
            stressed, changed = _side(doubled.books[name], b[name], ranks, dates)
            delta = _value((changed - base) / ranks) if ranks and base is not None and changed is not None else None
            accounts[name] = {"normal": ordinary, "doubled": stressed, "change_per_rank": delta}
        rows.append({**settings, "ranks": ranks, "accounts": accounts})
    return rows
