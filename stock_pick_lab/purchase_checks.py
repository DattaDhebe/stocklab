"""Check purchase evidence and cumulative readings across paper fills."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

from .economics import _raw_quote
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


def _prior_limits(previous, event):
    # The receipt must be visible and the fill strictly earlier. A simultaneous
    # trade counts toward the required quantity but cannot set a prior reading.
    index = bisect_left(previous, (event, event))
    return previous[index - 1][2:] if index else (None, None)


def _volume_review(market, check, history, grants, bought, totals, readings, unresolved):
    evidence = market.evidence
    source = evidence._source
    ticker = check["ticker"]
    floors = {}

    def compare(stage, day, event, observed, reading, required):
        floor = floors.get(day)
        previous, shortage = _prior_limits(readings[ticker, check["issuer"], day], event)
        if previous is not None:
            floor = max(floor or 0, previous)
        retired, disputed = history.retired_approvals(source.calendar[day], as_of=observed)
        if disputed or any(grant.clocks["event_at"] >= event for grant in retired):
            return "purchase_unverified", None
        prior = max((grant.volume for grant in retired if grant.volume is not None), default=None)
        if prior is not None:
            floor = max(floor or 0, prior)
        refused, unconfirmed = history.session_shortages(source.calendar[day], as_of=observed)
        # A later replacement can consume a trade before purchase without
        # changing what was known at an earlier approval.
        if unconfirmed or any(event <= clock <= observed for claim in refused for clock in claim.clocks.values()):
            return "purchase_unverified", None
        if refused:
            if stage == "purchase" and event <= history.recovery:
                return "purchase_unverified", None
            shortage = max(shortage or 0, *(claim.volume for claim in refused))
            floor = max(floor or 0, shortage)
        detail = {"stage": stage, "required": required, "reported": reading, "floor": floor}
        if shortage is not None:
            detail["shortage_floor"] = shortage
        if reading is None:
            # Another lot's reading alone cannot require a new count.
            # An explicit same-session shortage follows the listing.
            valid = day not in floors and shortage is None and prior is None
        else:
            valid = reading >= max(required, floor or 0)
            # A prior approval may lack a completed bar. A visible dispute
            # or withdrawal cannot turn a contradictory bar into an omission.
            if day in market.series.get(ticker, {}) or (ticker, day) in unresolved:
                bar, issue = _raw_quote(market, ticker, day)
                if issue:
                    return "purchase_unverified", detail
                valid = valid and reading <= bar.volume
        return (None if valid else "purchase_volume"), detail

    for grant in grants:
        if not grant.automatic:
            continue
        event = grant.clocks["event_at"]
        day = event[0].astimezone(source.zone).date()
        session = source.calendar.get(day)
        if (not session or not (session.opening, "") <= event <= (session.close, "")
                or not session.valid_at(event[0]) or evidence.issuers.get(ticker) != check["issuer"]
                or "ambiguous_listing" in evidence.blocked.get(ticker, ())
                or not evidence.first[ticker] <= day <= evidence._end[ticker]):
            return "purchase_unverified", None
        clocks, shares = totals.get((ticker, day), ([], [0]))
        required = shares[bisect_right(clocks, event[0])] + check["quantity"]
        reason, detail = compare("approval", day, event, grant.clocks["observed_at"], grant.volume, required)
        if reason:
            return reason, detail
        if grant.volume is not None:
            floors[day] = grant.volume
    day = bought.astimezone(source.zone).date()
    reading = session_volume(check["session_volume"])
    # Include the purchase itself and conservatively count simultaneous fills.
    clocks, shares = totals[ticker, day]
    return compare("purchase", day, (bought, ""), (bought, ""), reading, shares[bisect_right(clocks, bought)])


def _check(market, lot, row, totals, copies, readings, unresolved):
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
    reason, detail = _volume_review(market, row, history, grants, bought, totals, readings, unresolved)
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


def _events(lots, purchases):
    for first, last, lot in lots:
        if purchases:
            buy = lot["entry"]
            yield _clock(buy["received_at"]), _clock(buy["filled_at"]), first, last, lot, False
        if last:
            # A verified sale requires the execution and holding receipts
            # to exist by the time the sale itself was recorded.
            sale = lot["exit"]
            yield _clock(sale["received_at"]), _clock(sale["filled_at"]), first, last, lot, True


def _sale_volume(market, lot, day, sold, execution, totals, previous):
    ticker = lot["ticker"]
    clocks, shares = totals[ticker, day]
    minimum = max(shares[bisect_right(clocks, sold)], execution.get("volume", 0))
    floor, _ = _prior_limits(previous, (sold, ""))
    try:
        count = session_volume(execution["session_volume"])
    except ValueError:
        return False, None
    # A visible, matched execution has already passed the raw bar check.
    bar = market._outcome_market(day).series[ticker][day]
    return (max(minimum, floor or 0) <= count <= bar.volume,
            {"required": minimum, "reported": count, "floor": floor})


def purchase_issues(market, source, lots, *, verify_sale, settled, totals=None):
    """Only matching receipts may raise the minimum for a subsequent trade."""
    purchases = "purchase_checks" in source
    checks, visible, counts = {}, [], Counter()
    copies = defaultdict(list)
    for row in source.get("purchase_checks", ()):
        _require(type(row) is dict, "Expected a purchase receipt")
        if _instant(row.get("received_at")) > (market.evidence.cutoff, ""):
            continue
        _require(isinstance(row.get("lot_id"), str), "Expected a purchase lot identifier")
        checks[_label(row["lot_id"])] = row
        counts.update(_keys(row))
        _index_copies(row, copies)
        visible.append(_digest(row))
    if purchases:
        source["purchase_checks"] = sorted(visible)
    unresolved = set()
    if purchases and market.evidence.counts["unresolved"]:
        for _, _, terms in market.evidence._observations:
            bar = terms[0]
            if bar.date not in market.series.get(bar.key, {}):
                unresolved.add((bar.key, bar.date))
    if purchases and totals is None:
        totals = _fill_totals(lots)
    issues, details = {}, {}
    # A delayed reading must never lower an already established minimum.
    readings = defaultdict(list)
    events = _events(lots, purchases)
    for received, filled, first, last, lot, closing in sorted(events, key=lambda item: item[:2]):
        code = lot["id"]
        previous = readings[lot["ticker"], lot["issuer"], last if closing else first]
        row = checks.get(code)
        shortage = previous[-1][3] if previous else None
        if closing:
            if code in issues:
                continue
            reason, execution = verify_sale(first, last, lot)
            if reason:
                issues[code] = reason
                continue
            if execution.get("session_volume") is None:
                continue
            if totals is None:
                totals = _fill_totals(lots)
            valid, detail = _sale_volume(market, lot, last, filled, execution, totals, previous)
            if detail:
                details.setdefault(code, {})["sale_volume"] = detail
            if not valid:
                issues[code] = "sale_volume"
                continue
            if not settled(first, last, lot):
                continue
            count = detail["reported"]
        elif row is None:
            issues[code] = "purchase_missing"
            continue
        elif any(counts[key] > 1 for key in _keys(row)):
            issues[code] = "purchase_ambiguous"
            continue
        else:
            try:
                # A ticker reassigned after purchase can hide the old issuer's
                # bars. Keep corrections received by the current review cutoff.
                purchase = market._outcome_market(first)
                reason, detail = _check(purchase, lot, row, totals, copies, readings, unresolved)
                if detail:
                    details[code] = detail
            except (ValueError, KeyError, TypeError, OverflowError):
                reason = "purchase_unverified"
            if reason:
                issues[code] = reason
                continue
            count = row["session_volume"]
            if detail and "shortage_floor" in detail["purchase_volume"]:
                shortage = max(shortage or 0, detail["purchase_volume"]["shortage_floor"])
        if count is not None:
            high = max(previous[-1][2] if previous else 0, count)
            previous.append(((received, ""), (filled, ""), high, shortage))
    return issues, details
