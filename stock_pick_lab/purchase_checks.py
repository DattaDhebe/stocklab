"""Check paper purchase evidence before computing either outcome of a sale."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

from .entry_history import EntryHistory, _instant, session_volume
from .evidence import _clock, _label, _require
from .validation import _digest

_FIELDS = {"lot_id", "entry_id", "ticker", "issuer", "received_at", "approval_id",
           "quantity", "session_volume", "entry_history"}


def _fill_totals(lots):
    # Include every visible purchase and sale, even disputed ones. Omitting a
    # losing or disputed lot would make later volume checks easier to pass.
    rows = defaultdict(list)
    for first, last, lot in lots:
        for day, fill in ((first, lot["entry"]), (last, lot["exit"])):
            if fill is not None:
                rows[lot["ticker"], day].append((_clock(fill["filled_at"]), fill["quantity"]))
    totals = {}
    for key, orders in rows.items():
        clocks, shares = [], [0]
        for when, quantity in sorted(orders):
            clocks.append(when)
            shares.append(shares[-1] + quantity)
        totals[key] = clocks, shares
    return totals


def _volume_review(market, check, grants, bought, totals, readings):
    source = market.evidence._source
    ticker = check["ticker"]
    floors = {}

    def compare(stage, day, event, reading, required):
        bar = market.series.get(ticker, {}).get(day)
        floor = floors.get(day)
        earlier = readings[ticker, check["issuer"], day]
        # Receipt <= event and fill < event. A simultaneous fill cannot
        # become an earlier reading just because its lot was listed first.
        index = bisect_left(earlier, (event, event))
        if index:
            floor = max(floor or 0, earlier[index - 1][2])
        detail = {"stage": stage, "required": required, "reported": reading, "floor": floor}
        if reading is None:
            # A different lot constrains a supplied reading, but does not
            # turn this proposal's optional quote into a required field.
            valid = day not in floors
        else:
            valid = reading >= max(required, floor or 0) and (bar is None or reading <= bar.volume)
        return (None if valid else "purchase_volume"), detail

    for grant in grants:
        if not grant.automatic:
            continue
        event = grant.clocks["event_at"]
        day = event[0].astimezone(source.zone).date()
        session = source.calendar.get(day)
        if (not session or not (session.opening, "") <= event <= (session.close, "")
                or not session.valid_at(event[0])):
            return "purchase_unverified", None
        clocks, shares = totals.get((ticker, day), ([], [0]))
        required = shares[bisect_right(clocks, event[0])] + check["quantity"]
        reason, detail = compare("approval", day, event, grant.volume, required)
        if reason:
            return reason, detail
        if grant.volume is not None:
            floors[day] = grant.volume
    day = bought.astimezone(source.zone).date()
    reading = session_volume(check["session_volume"])
    # Include the purchase itself and conservatively count simultaneous fills.
    clocks, shares = totals[ticker, day]
    return compare("purchase", day, (bought, ""), reading, shares[bisect_right(clocks, bought)])


def _check(market, lot, row, totals, copies, readings):
    entry = lot["entry"]
    instant = _instant(entry["filled_at"])
    bought = instant[0]
    if (row.keys() != _FIELDS or row["entry_id"] != entry["id"]
            or any(row[k] != lot[k] for k in ("ticker", "issuer"))
            or type(row["quantity"]) is not int or row["quantity"] != entry["quantity"]
            or _instant(row["received_at"]) != _instant(entry["received_at"])):
        return "purchase_unverified", None
    history = EntryHistory(row, bought, sizing=True)
    owner = row["entry_history"]["proposal_id"]
    conflict = history.purchase_conflict(row, bought, copies.get(owner, ()))
    if conflict:
        return "purchase_unverified", {"purchase_conflict": conflict}
    if (any(history.counts[k] for k in ("conflicts", "step_only", "decision_only"))
            or history.through and history.through >= instant):
        return "purchase_unverified", None
    grants = sorted(history.grants.values(), key=lambda item: item.clocks["observed_at"])
    if (not grants or history.grants.get(_label(row["approval_id"])) is not grants[-1]
            or len({g.clocks["observed_at"] for g in grants}) != len(grants)):
        return "purchase_unverified", None
    reason, detail = _volume_review(market, row, grants, bought, totals, readings)
    return reason, {"purchase_volume": detail} if detail else None


def _keys(row):
    yield "lot", row["lot_id"]
    if isinstance(row.get("entry_id"), str):
        yield "entry", row["entry_id"]
    history = row.get("entry_history")
    if isinstance(history, dict) and isinstance(history.get("proposal_id"), str):
        yield "proposal", history["proposal_id"]


def _index_copies(row, copies):
    """Keep cross-references even if the enclosing receipt turns out to be duplicated."""
    history = row.get("entry_history")
    if not isinstance(history, dict):
        return
    for source in ("steps", "decisions"):
        events = history.get(source)
        if not isinstance(events, list):
            continue
        for event in events:
            if isinstance(event, dict):
                owner = event.get("proposal_id")
                if isinstance(owner, str) and owner != history.get("proposal_id"):
                    copies[owner].append((source, event))


def purchase_issues(market, source, lots):
    """An explicitly supplied inventory must cover each visible lot once."""
    if "purchase_checks" not in source:
        return {}, {}
    checks, visible, counts = {}, [], Counter()
    copies = defaultdict(list)
    for row in source["purchase_checks"]:
        _require(type(row) is dict, "Expected a purchase receipt")
        if _instant(row.get("received_at")) > (market.evidence.cutoff, ""):
            continue
        _require(isinstance(row.get("lot_id"), str), "Expected a purchase lot identifier")
        checks[_label(row["lot_id"])] = row
        counts.update(_keys(row))
        _index_copies(row, copies)
        visible.append(_digest(row))
    source["purchase_checks"] = sorted(visible)
    totals = _fill_totals(lots)
    issues, details = {}, {}
    # Process purchases by receipt, independent of sale order. Keep a prefix
    # maximum so an earlier approval can query only what was available then.
    readings = defaultdict(list)

    def order(item):
        entry = item[2]["entry"]
        return _clock(entry["received_at"]), _clock(entry["filled_at"])

    for day, _, lot in sorted(lots, key=order):
        code = lot["id"]
        row = checks.get(code)
        if row is None:
            issues[code] = "purchase_missing"
        elif any(counts[key] > 1 for key in _keys(row)):
            issues[code] = "purchase_ambiguous"
        else:
            try:
                reason, detail = _check(market, lot, row, totals, copies, readings)
                if detail:
                    details[code] = detail
            except (ValueError, KeyError, TypeError, OverflowError):
                reason = "purchase_unverified"
            if reason:
                issues[code] = reason
            elif row["session_volume"] is not None:
                previous = readings[lot["ticker"], lot["issuer"], day]
                high = max(previous[-1][2] if previous else 0, row["session_volume"])
                previous.append((_instant(row["received_at"]), _instant(lot["entry"]["filled_at"]), high))
    return issues, details
