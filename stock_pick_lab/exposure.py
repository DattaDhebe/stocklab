"""One-cutoff gross long exposure across explicitly linked local equity listings."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .arithmetic import checked_float, research_arithmetic
from .collection import _canonical, _read
from .data import _identity
from .evidence import (
    Evidence,
    _clock,
    _day,
    _label,
    _Manifest,
    _number,
    _require,
    _source_id,
    _unique,
)


def _ticker(row):
    venue, symbol = _identity(*row["ticker"].split(":"))
    _require(venue != "INDEX", "An index is not a holding")
    return f"{venue}:{symbol}"


def _currency(code):
    _require(re.fullmatch("[A-Z]{3}", code), "Expected a three-letter currency code")
    return code


def _rows(data, name, fields):
    records = data[name]
    expected = set(fields.split())
    _require(isinstance(records, list) and all(isinstance(row, dict) and row.keys() == expected
                                              for row in records), f"Invalid {name} fields")
    return records


def _plan(path, cutoff):
    limit = 1024 * 1024
    with Path(path).open("rb") as file:
        raw = file.read(limit + 1)
    _require(len(raw) <= limit, "Use an exposure manifest up to 1 MiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_float=checked_float)
    _require(isinstance(data, dict) and data.keys() <= {
        "version", "positions_at", "basis", "base_currency", "max_price_age_hours",
        "max_fx_age_hours", "positions", "links", "fx",
    }, "Unknown exposure fields")
    _require(type(data["version"]) is int and data["version"] == 1 and data["basis"] == "raw_close",
             "Expected a version 1 raw_close exposure manifest")
    _require(_clock(data["positions_at"]) == cutoff, "Quantities must be stated at the common cutoff")
    _currency(data["base_currency"])
    for field in ("max_price_age_hours", "max_fx_age_hours"):
        hours = data.setdefault(field, 24)
        _require(type(hours) is int and 1 <= hours <= 24, f"{field} must be 1 to 24")
    positions = _rows(data, "positions", "ticker issuer quantity")
    _require(positions, "Specify at least one position")
    for row in positions:
        row["ticker"] = _ticker(row)
        _label(row["issuer"])
        _require(type(row["quantity"]) is int and 1 <= row["quantity"] <= 10**12,
                 "Use positive whole-share quantities up to one trillion")
    return data


def _links(data, cutoff):
    links = defaultdict(list)
    fields = ("ticker issuer source_id global_issuer from through "
              "received_at verified_at verified_by_user")
    for row in _rows(data, "links", fields):
        key = _ticker(row)
        _source_id(row["source_id"])
        _label(row["issuer"])
        _label(row["global_issuer"])
        verified = _clock(row["verified_at"])
        _require(_clock(row["received_at"]) <= verified and type(row["verified_by_user"]) is bool
                 and _day(row["from"]) <= _day(row["through"]), "Invalid identity review")
        if verified <= cutoff:
            links[key].append(row)
    return links


def _quotes(data, cutoff):
    quotes = defaultdict(list)
    fields = "currency base_currency source_id rate observed_at received_at"
    for row in _rows(data, "fx", fields):
        observed, received = _clock(row["observed_at"]), _clock(row["received_at"])
        currency = _currency(row["currency"])
        _source_id(row["source_id"])
        _number(row["rate"], 1e-9, 1e9)
        _require(currency != row["base_currency"] == data["base_currency"] and observed <= received,
                 "Expected a dated direct FX quote into the base currency")
        if received <= cutoff:
            quotes[currency].append(row)
    return quotes


def _venue(source, cutoff, max_hours):
    """Retain receipts until the common instant even after local midnight."""
    zone_day = cutoff.astimezone(source.zone).date()
    source.calendar = {day: s for day, s in source.calendar.items() if s.opening <= cutoff}
    if not source.calendar:
        return "session_pending"
    session = source.calendar[next(reversed(source.calendar))]
    if session.decision > cutoff:
        return "session_pending"
    if cutoff - session.close > timedelta(hours=max_hours):
        return "close_stale"
    if not session.valid_at(session.decision) or not session.valid_at(cutoff):
        return "calendar_unavailable"
    return Evidence(source, zone_day, cutoff)


def _fx(row, data, quotes, cutoff):
    if row["currency"] == data["base_currency"]:
        row["rate"] = 1
        return None
    available = quotes.get(row["currency"], [])
    if not available:
        return "fx_missing"
    observed = max(_clock(q["observed_at"]) for q in available)
    if cutoff - observed > timedelta(hours=data["max_fx_age_hours"]):
        return "fx_stale"
    matches = [q for q in available if _clock(q["observed_at"]) == observed]
    if len({q["rate"] for q in matches}) != 1:
        return "fx_conflict"
    quote = min(matches, key=lambda q: (_clock(q["received_at"]), q["source_id"]))
    row.update(rate=quote["rate"], fx_observed_at=observed.isoformat(),
               fx_received_at=_clock(quote["received_at"]).isoformat(), fx_source=quote["source_id"])
    return None


def _mark(row, view, links, data, quotes, cutoff):
    if isinstance(view, str):
        return view
    ticker = row["ticker"]
    day = view.sessions[-1]
    row.update(session=day.isoformat(), currency=view.currency, unit_scale=view.unit_scale,
               close_at=view._source.calendar[day].close.isoformat())
    if (view.issuers.get(ticker) != row["issuer"] or view._end[ticker] < view.as_of
            or "ambiguous_listing" in view.blocked.get(ticker, ())):
        return "issuer_unavailable"
    # Reject an overlapping remapping even when it covers just one side of local midnight.
    active = [link for link in links.get(ticker, ())
              if _day(link["from"]) <= view.as_of and day <= _day(link["through"])]
    if len(active) > 1:
        return "link_conflict"
    if (not active or _day(active[0]["from"]) > day or _day(active[0]["through"]) < view.as_of
            or not active[0]["verified_by_user"] or active[0]["issuer"] != row["issuer"]
            or active[0]["source_id"] != view._source.profile["source_id"]):
        return "link_unverified"
    row.update(global_issuer=active[0]["global_issuer"], link_verified_at=active[0]["verified_at"])
    if day not in view._inventory or (ticker, day) in view._unresolved_actions:
        return "actions_unknown"
    bar = next((b for b in reversed(view.raw_bars) if b.date == day and b.key == ticker), None)
    if not bar or not bar.volume:
        return "close_unavailable"
    row.update(close=bar.close, close_received_at=view.received[ticker][day].isoformat())
    if reason := _fx(row, data, quotes, cutoff):
        return reason
    local = row["quantity"] * Decimal(str(bar.close)) * Decimal(str(view.unit_scale))
    row.update(local_value=format(local, "f"), value=format(local * Decimal(str(row["rate"])), "f"))
    return None


def _aggregate(rows):
    if any(row["reason"] for row in rows):
        return {"status": "withheld", "total_value": None, "issuers": None, "largest_issuer_pct": None}
    holdings = defaultdict(list)
    for row in rows:
        holdings[row["global_issuer"]].append(row)
    total = sum(Decimal(r["value"]) for r in rows)
    issuers = []
    for issuer, positions in holdings.items():
        value = sum(Decimal(r["value"]) for r in positions)
        issuers.append({"global_issuer": issuer, "tickers": sorted(r["ticker"] for r in positions),
                        "value": format(value, "f"), "weight_pct": round(float(value * 100 / total), 6)})
    issuers.sort(key=lambda group: (-Decimal(group["value"]), group["global_issuer"]))
    return {"status": "complete", "total_value": format(total, "f"),
            "issuers": issuers, "largest_issuer_pct": issuers[0]["weight_pct"]}


def portfolio_exposure(manifest: Path, evidence: list[Path], as_of: str) -> dict:
    """Value declared whole-share holdings at one instant without comparing screening scores."""
    try:
        cutoff = _clock(as_of)
        data = _plan(manifest, cutoff)
        links, quotes = _links(data, cutoff), _quotes(data, cutoff)
        venues, synthetic = {}, set()
        for path in evidence:
            source = _Manifest(_read(path)[0])
            if source.exchange in venues:
                venues[source.exchange] = "duplicate_venue"
                continue
            view = _venue(source, cutoff, data["max_price_age_hours"])
            venues[source.exchange] = view
            synthetic.add(view.synthetic if isinstance(view, Evidence) else source.profile["synthetic"])
        rows = data["positions"]
        counts = Counter(row["ticker"] for row in rows)
        provenance = {venue: view.input_id if isinstance(view, Evidence) else view
                      for venue, view in venues.items()}
        inputs = {**data, "positions_at": cutoff.isoformat(), "fx": quotes, "links": links,
                  "venues": provenance}
        input_id = hashlib.sha256(_canonical(inputs)).hexdigest()
        identity = defaultdict(set)
        with research_arithmetic():
            for row in rows:
                venue = row["ticker"].split(":")[0]
                if counts[row["ticker"]] > 1:
                    row["reason"] = "duplicate_position"
                elif len(synthetic) > 1:
                    row["reason"] = "mixed_evidence"
                else:
                    row["reason"] = _mark(row, venues.get(venue, "missing_venue"),
                                          links, data, quotes, cutoff)
                if "global_issuer" in row:
                    identity[venue, row["issuer"]].add(row["global_issuer"])
            for row in rows:
                venue = row["ticker"].split(":")[0]
                if len(identity[venue, row["issuer"]]) > 1:
                    row["reason"] = "link_conflict"
            totals = _aggregate(rows)
        return {"schema_version": 1, "as_of": cutoff.isoformat(), "basis": data["basis"],
                "input_id": input_id, "venue_inputs": provenance, "base_currency": data["base_currency"],
                "synthetic": any(synthetic), "max_price_age_hours": data["max_price_age_hours"],
                "max_fx_age_hours": data["max_fx_age_hours"], "positions": rows, **totals,
                "limitations": [
                    "Gross long equity only. No cash, liabilities, fees, income or execution.",
                    "Closes are asynchronous. Calendars, issuer links and FX are supplied and unverified.",
                ]}
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid exposure manifest or venue evidence") from None
