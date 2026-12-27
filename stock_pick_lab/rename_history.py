"""Check one security change at the decision clock. Isolate feature history from executions."""

from copy import copy
from dataclasses import replace
from datetime import date

from .data import _identity
from .evidence import _clock, _day, _label, _number, _require, _source_id

_FIELDS = {"date", "old", "new", "issuer", "old_id", "new_id", "previous_close",
           "old_received_at", "new_received_at"}
_FIT = {"model_id", "training_start", "trained_through", "released_at", "completed", "distinct_dates",
        "prior", "intercept", "slope"}


def _date(text):
    _require(type(text) is str, "Expected a session date")
    return _day(text)


def _annual_fit(model, year, zone):
    _require(type(model) is dict and set(model) == _FIT and type(model["model_id"]) is str,
             "Expected a dated annual model")
    _source_id(model["model_id"])
    start, end = _date(model["training_start"]), _date(model["trained_through"])
    released = _clock(model["released_at"], zone=zone).astimezone(zone).date()
    dates, count = model["distinct_dates"], model["completed"]
    _require(end < released < date(year, 1, 1) and (end - start).days >= 1095
             and type(dates) is int and type(count) is int and count >= 300
             and 120 <= dates <= min(count, (end - start).days + 1),
             "Annual fit must be released before the test year with sufficient mature training evidence")
    _require(0 < _number(model["prior"]) < 1, "Expected an annual reference frequency")
    for field in ("intercept", "slope"):
        _number(model[field], -100, 100)


def check_plan(market, plan):
    profile = market.evidence._source.profile
    fields = {"format", "source_id", "calendar_id", "exchange", "start", "changes", "annual"}
    _require(type(plan) is dict and set(plan) == fields and type(plan["format"]) is int and plan["format"] == 1
             and all(plan[k] == profile[k] for k in ("source_id", "calendar_id", "exchange")),
             "Expected a version 1 history review for this evidence source, venue and calendar")
    positions = {day: i for i, day in enumerate(market.sessions)}
    start = positions.get(_date(plan["start"]), -1)
    _require(start >= market.lookback - 1 and len(positions) - start <= 10000,
             "Select up to 10000 signal dates with 253 scheduled sessions of history")
    years = {str(d.year) for d in market.sessions[start:]}
    _require(type(plan["annual"]) is dict and plan["annual"].keys() <= years, "Unexpected model year")
    for year, pair in plan["annual"].items():
        _require(type(pair) is dict and set(pair) == {"original", "linked"}, "Supply both annual models")
        for model in pair.values():
            _annual_fit(model, int(year), market.evidence._source.zone)
    changes = plan["changes"]
    _require(type(changes) is list and 0 < len(changes) <= 500, "Provide 1 to 500 security changes")
    used, securities, changes_by_date = set(), set(), []
    for row in changes:
        _require(type(row) is dict and set(row) == _FIELDS, "Unexpected security change fields")
        i = positions.get(_date(row["date"]), -1)
        _require(i > 0 and i + market.lookback - 1 > start, "Change outside the feature review window")
        for field in ("old", "new"):
            key = row[field]
            _require(type(key) is str and key.count(":") == 1, "Expected a qualified ticker")
            venue, symbol = _identity(*key.split(":"))
            _require(key == f"{venue}:{symbol}" and venue == market.exchange and key not in used,
                     "Use unique canonical tickers on one exchange without chained changes")
            used.add(key)
        for field in ("issuer", "old_id", "new_id"):
            _require(type(row[field]) is str, "Expected a security identifier")
            _label(row[field])
        identifiers = {row["old_id"], row["new_id"]}
        _require(securities.isdisjoint(identifiers), "A security cannot identify multiple changes")
        securities.update(identifiers)
        _number(row["previous_close"], 1e-8, 1e12)
        for field in ("old_received_at", "new_received_at"):
            _clock(row[field], zone=market.evidence._source.zone)
        changes_by_date.append((i, row))
    return start, sorted(changes_by_date, key=lambda x: (x[0], x[1]["new"]))


def _check(prefix, row, prior, first, window):
    old, new, owner = row["old"], row["new"], row["issuer"]
    if row["old_id"] != row["new_id"]:
        return "security_mismatch"
    if prefix.issuers.get(old) != owner or prefix.issuers.get(new) != owner:
        return "owner_mismatch"
    if (prefix.first[new] != first or prefix._end[old] != prior or prefix._end[new] < prefix.as_of
            or not all(r[5] for r in prefix._listings if r[0] in (old, new))):
        return "interval_conflict"
    if any(prefix.blocked.get(new, ())) or set(prefix.blocked.get(old, ())) - {"listing_ineligible"}:
        return "listing_blocked"
    # Count even conflicting, withdrawn and unlisted aliases. Accepted prices
    # alone can hide competing claims discarded by ordinary evidence loading.
    if any(r[1] == owner and r[0] not in (old, new) and r[4] >= window[0] for r in prefix._listings):
        return "competing_listing"
    for _, _, (bar, issuer, _, _) in prefix._observations:
        if (bar.date >= window[0] and (issuer == owner or bar.key in (old, new))
                and (issuer != owner or bar.key != (old if bar.date < first else new))):
            return "competing_observation"
    if not prefix.calendar_current or prefix.calendar_history_gap(len(window)):
        return "calendar_gap"
    if any(d not in prefix._inventory for d in window):
        return "missing_action_review"
    for key in (old, new):
        if (any(a["ex_date"] >= window[0] for a in prefix.actions.get(key, ()))
                or any(k == key and d >= window[0] for k, d in prefix._unresolved_actions)):
            return "action_break"
    prices = {(b.key, b.date): b for b in prefix.raw_bars if b.key in (old, new) and b.date >= window[0]}
    for day in window:
        bar = prices.get((old if day < first else new, day))
        if bar is None or bar.volume <= 0:
            return "price_gap"
    if prices[old, prior].close != row["previous_close"]:
        return "price_break"
    return "linked"


def first_close(market, index, row):
    """A late identity record or a later repair cannot create a connection retroactively."""
    prior, first = market.sessions[index - 1:index + 1]
    source = market.evidence._source
    for field, day in (("old_received_at", prior), ("new_received_at", first)):
        arrival = _clock(row[field])
        session = source.calendar[day]
        if not session.close <= arrival <= session.decision:
            return "late_evidence"
    prior_view = market.at(index - 1)
    if (prior_view.issuers.get(row["old"]) != row["issuer"] or prior_view.blocked.get(row["old"])
            or prior not in prior_view.received.get(row["old"], {})):
        return "owner_mismatch" if prior_view.issuers.get(row["old"]) != row["issuer"] else "missing_predecessor"
    previous = next(b for b in prior_view.raw_bars if b.key == row["old"] and b.date == prior)
    if previous.close != row["previous_close"]:
        return "price_break"
    view = market.at(index)
    return _check(view, row, prior, first, view.sessions[-market.lookback:])


def overlay(prefix, active, lookback):
    """Return a temporary signal projection and one reason for every active change."""
    view = copy(prefix)
    view.first = prefix.first.copy()
    window = prefix.sessions[-lookback:]
    statuses, additions = {}, []
    for i, row in active:
        prior, first = prefix.sessions[i - 1:i + 1]
        status = _check(prefix, row, prior, first, window)
        statuses[row["new"]] = status
        if status == "linked":
            old, new = row["old"], row["new"]
            view.first[new] = window[0]
            symbol = new.split(":")[1]
            additions.extend(replace(b, symbol=symbol) for b in prefix.raw_bars
                             if b.key == old and window[0] <= b.date < first)
    if not additions:
        return None, statuses
    # No corporate actions in the copied window. Build both signal inputs
    # on the isolated projection, never on the original market or its book.
    view.bars = prefix.bars + additions
    view.raw_bars = prefix.raw_bars + additions
    return view, statuses
