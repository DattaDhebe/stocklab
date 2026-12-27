"""Measure reuse of dated issuer decisions across rank-funded spaced accounts."""

from collections import Counter
from dataclasses import replace
from datetime import date
from itertools import product

from .data import _identity
from .evidence import _day, _label, _require
from .horizon_account_metrics import _book_sales
from .spacing_metrics import check_vote

_STAGES = ("offers", "confirmed", "proposed", "reserved", "attempts", "filled", "completed")
_SHARED = ("horizon", "cohort", "allocation", "first_signal", "last_signal", "planned_dates")
_COSTS = ("normal", "doubled")
_STOPS = ("standard", "adverse")


def _check_forecasts(pair):
    settings = pair.settings
    first, last = _day(settings["first_signal"]), _day(settings["last_signal"])
    _require(first <= last and settings["cohort"] in ("all", "earlier", "later")
             and settings["allocation"] == "rank"
             and {"swing": 15, "positional": 90}.get(settings["horizon"]) == pair.length
             and settings["planned_dates"] == len(pair.indexes) > 0
             and pair.first == min(pair.indexes) and pair.end == max(pair.indexes) + pair.length
             and (len(pair.indexes) == 1) == (first == last)
             and (pair.due is None or (type(pair.due) is date and last < pair.due))
             and (pair.through is None or (type(pair.through) is date and first <= pair.through
                                          and (not pair.due or pair.through <= pair.due))),
             "Invalid overlap schedule")
    venue = None
    ranks, tickers, dates = set(), set(), set()
    for key, row in pair.forecasts.items():
        _require(type(key) is tuple and len(key) == 3 and all(type(v) is str for v in key)
                 and isinstance(row, dict), "Invalid overlap forecast")
        signal, ticker, issuer = key
        day = _day(signal)
        rank = row.get("rank")
        _require(pair.through is not None and first <= day <= min(last, pair.through)
                 and ticker.count(":") == 1 and ticker == row.get("ticker") and issuer == row.get("issuer")
                 and type(rank) is int and 1 <= rank <= 3 and (day, rank) not in ranks
                 and (day, ticker) not in tickers, "Unmatched or duplicate overlap forecast")
        exchange, symbol = _identity(*ticker.split(":"))
        _require(ticker == f"{exchange}:{symbol}" and exchange != "INDEX"
                 and venue in (None, exchange), "Inconsistent overlap listing")
        venue = exchange
        _label(issuer)
        check_vote(row)
        ranks.add((day, rank))
        tickers.add((day, ticker))
        dates.add(day)
    _require(len(dates | {first, last}) <= len(pair.indexes), "Too many forecast dates")


def _grid(pairs):
    """One common schedule and shortlist, changing only the declared settings."""
    _require(len(pairs) in (4, 8), "Expected the full rank scenario grid")
    base = pairs[0]
    shared = {k: base.settings[k] for k in _SHARED}
    _check_forecasts(base)
    reviews = ("none",) if base.settings["review"] == "none" else ("first_close", "second_close")
    expected = list(product(_COSTS, _STOPS, reviews))
    reference = base.books["spaced"]
    notices, found = {}, {}
    for pair in pairs:
        settings, book = pair.settings, pair.books["spaced"]
        key = costs, stop, review = settings["costs"], settings["stop"], settings["review"]
        _require(key in expected and key not in found and all(settings[k] == v for k, v in shared.items())
                 and pair.indexes == base.indexes and pair.first == base.first and pair.end == base.end
                 and pair.length == base.length and pair.due == base.due and pair.through == base.through
                 and pair.forecasts == base.forecasts, "Overlap scenarios need the same offers and schedule")
        _require(book.selection == "original" and book.confirmation == "spaced" and book.allocation == "rank"
                 and book.adverse is (stop == "adverse") and book.initial == reference.initial
                 and book.terms == replace(reference.terms, multiple=1 if costs == "normal" else 2)
                 and notices.setdefault(review, book.notices) == book.notices
                 and (review != "none" or not book.notices), "Inconsistent rank scenario settings")
        found[key] = pair
    _require(len(found) == len(expected), "Incomplete rank scenario grid")
    return shared, [found[key] for key in expected]


def _stage(book, key, row):
    """Return the last stage reached. A positive-sized cost refusal is still a proposal."""
    status, reason, rank = book.trail[key]
    _require(type(rank) is int and rank == row["rank"] and type(reason) is str and reason
             and status in ("skipped", "reservation", "unfilled", "entry", "completed"),
             "Inconsistent ranked disposition")
    rejected = None
    if book._flag(row, _day(key[0])):
        rejected = "issuer_notice"
    elif row["original"] != "kept":
        rejected = "original_rejection"
    elif row["spaced"] != "kept":
        rejected = "spaced_veto"
    if rejected:
        _require(status == "skipped" and reason == rejected, "Contradictory confirmation")
        return "offers"
    _require(reason not in ("issuer_notice", "original_rejection", "spaced_veto"),
             "Unexpected confirmation refusal")
    if status == "skipped":
        return "proposed" if reason == "cost_hurdle" else "confirmed"
    if status in ("reservation", "entry"):
        _require(reason == status, "Conflicting open order")
    return {"reservation": "reserved", "unfilled": "attempts", "entry": "filled", "completed": "completed"}[status]


def _account(pair, samples, bit):
    book = pair.books["spaced"]
    _require(isinstance(book.trail, dict), "Missing overlap dispositions")
    sales = _book_sales(book)
    orders = book.order_report()
    _require(orders and orders["reconciled"], "Missing order reconciliation")
    account = book.report(pair.due, None)
    halt = _day(book.halt["date"]) if book.halt else None
    _require((not halt and book.last == pair.through)
             or (halt and pair.through and _day(pair.settings["first_signal"]) <= halt <= pair.through
                 and (not book.last or book.last <= halt)), "Invalid last account close")
    lots = {(str(lot.signal), lot.row["ticker"], lot.row["issuer"]): lot.entered for lot in book.lots}
    _require(len(lots) == len(book.lots), "Duplicate unsettled order")

    counts = dict.fromkeys(_STAGES, 0)
    skipped, refused = Counter(), Counter()
    unreached = 0
    for key, row in pair.forecasts.items():
        signal, _, issuer = key
        if halt and signal >= book.halt["date"]:
            unreached += 1
            continue
        _require(key in book.trail and book.last and signal <= str(book.last), "Missing considered offer")
        reached = _stage(book, key, row)
        status, reason, _ = book.trail[key]
        if status == "skipped":
            skipped[reason] += 1
        elif status == "unfilled":
            refused[reason] += 1
        elif status in ("reservation", "entry"):
            _require(lots.pop(key, None) is (status == "entry"), "Inconsistent unsettled order")
        if status in ("unfilled", "entry", "completed"):
            _require(signal < str(book.last), "Attempt before the next session")
        # Each setting occupies one bit, even if several listings identify
        # this issuer. Only one may actually be reserved in this account.
        identity = signal, issuer
        for stage in _STAGES:
            counts[stage] += 1
            previous = samples[stage].get(identity, 0)
            if stage == "reserved":
                _require(not previous & bit, "Duplicate dated issuer reservation")
            samples[stage][identity] = previous | bit
            if stage == reached:
                break

    opening = orders["opening"]
    _require(not lots and counts["offers"] == len(book.trail) == orders["considered"]
             and dict(skipped) == orders["reasons"] and dict(refused) == opening["reasons"]
             and counts["attempts"] == opening["filled"] + opening["unfilled"]
             and counts["filled"] == opening["filled"]
             and all(counts[k] == orders[k] for k in ("proposed", "reserved", "completed")),
             "Unreconciled rank account stages")
    exits = [sale["day"] for sale in sales.values()]
    _require(not exits or max(exits) <= str(book.last), "Sale after the last known account close")
    return {
        **{k: pair.settings[k] for k in ("costs", "stop", "review")}, **counts,
        **{k: account[k] for k in ("complete", "last_valued", "unfilled", "open_positions",
                                   "pending_orders", "unresolved", "halt")},
        "unreached": unreached, "order_digest": orders["digest"],
        "first_sale": min(exits, default=None), "last_sale": max(exits, default=None),
    }


def _summary(sample, records, scenarios):
    # Settings have identical sets exactly when they share membership in
    # every observed pattern. There are at most 255 nonempty patterns.
    patterns = Counter(sample.values())
    sets = {frozenset(mask for mask in patterns if mask & (1 << i)) for i in range(scenarios)}
    histogram = Counter()
    for mask, count in patterns.items():
        histogram[mask.bit_count()] += count
    dates = {day for day, _ in sample}
    appearances = sum(n * count for n, count in histogram.items())
    return {
        "records": records, "aliases": records - appearances, "appearances": appearances,
        "distinct_signal_issuer": len(sample), "distinct_signal_dates": len(dates),
        "distinct_issuers": len({issuer for _, issuer in sample}), "distinct_sets": len(sets),
        "repeated_pairs": len(sample) - histogram[1], "repeat_appearances": appearances - len(sample),
        "multiplicity": {str(k): histogram[k] for k in sorted(histogram)},
        "first_signal": min(dates, default=None), "last_signal": max(dates, default=None),
    }


def overlap(pairs):
    """Count each signal and issuer once per setting, regardless of listings or selling date.

    An unfinished account contributes its observed prefix only. Unique completed
    decisions bound the number of opportunities, without implying independence.
    """
    shared, grid = _grid(tuple(pairs))
    samples = {k: {} for k in _STAGES}
    accounts = [_account(pair, samples, 1 << i) for i, pair in enumerate(grid)]
    stages = {k: _summary(samples[k], sum(row[k] for row in accounts), len(grid)) for k in _STAGES}
    complete = all(row["complete"] for row in accounts)
    return {
        **shared, "account": "spaced", "scenarios": len(accounts),
        "due": str(grid[0].due) if grid[0].due else None,
        "through": str(grid[0].through) if grid[0].through else None,
        "complete": complete, "accounts": accounts, **stages,
        "opportunity_ceiling": stages["completed"]["distinct_signal_issuer"] if complete else None,
        "independent_validation": False,
    }
