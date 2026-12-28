"""Prospective corporate action checks, independent of adjusted history and votes."""

from collections import Counter, defaultdict
from datetime import date, datetime
from typing import NamedTuple

from .calendar_receipts import canonical
from .evidence import _clock, _day, _require
from .validation import _digest

_CLOCKS = ("received_at", "reviewed_at", "expires_at", "source_expires_at", "basis_expires_at")
_FIELDS = {"ticker", "issuer", "from", "through", "complete", *_CLOCKS}


class _Receipt(NamedTuple):
    ticker: str
    issuer: str
    start: date
    through: date
    received: datetime
    reviewed: datetime
    expires: datetime
    source_expires: datetime
    basis_expires: datetime
    complete: bool


def parse_entry_reviews(rows, key):
    """Validate all records, including those invisible at the current cutoff."""
    unique = {}
    for row in rows:
        _require(row.keys() == _FIELDS and type(row["complete"]) is bool
                 and all(isinstance(row[k], str) for k in _FIELDS - {"complete"})
                 and row["ticker"].count(":") == 1, "Invalid entry review fields")
        start, through = _day(row["from"]), _day(row["through"])
        times = [_clock(row[k]) for k in _CLOCKS]
        _require(start <= through and times[0] <= times[1] < min(times[2:]),
                 "Invalid entry review dates, receipt order or expiry")
        unique[_Receipt(*key(row), start, through, *times, row["complete"])] = None
    return tuple(unique)


def _session(evidence, cutoff, intraday):
    source = evidence._source
    # A proposal at the closing instant belongs to that session. A daily
    # signal, even at the same instant, is based on the completed bar.
    if intraday:
        day = evidence.sessions[-1]
        prior = evidence.sessions[-2] if len(evidence.sessions) >= 2 else None
    else:
        prior = evidence.sessions[-1]
        if prior != evidence.as_of:
            return prior, None, (), "cutoff_missing"
        day = next((d for d in source.calendar if d > prior), None)
    if day is None:
        return prior, None, (), "session_missing"
    session = source.calendar[day]
    if session.calendar_start is None or session.calendar_start > cutoff:
        return prior, None, (), "calendar_unavailable"
    terms = (session.opening, session.close, session.quote_open, session.quote_close,
             session.calendar_start, session.calendar_end,
             canonical(session.calendar_received) if session.calendar_received else None, session.review_digest)
    issue = None
    if prior is None or (day - prior).days > 7:
        issue = "session_gap"
    elif not session.valid_at(cutoff):
        issue = "calendar_expired"
    elif cutoff >= session.close:
        issue = "session_closed"
    return prior, day, terms, issue


def _coverage(day, cutoff, listings, receipts, session):
    old, new = listings
    if len(old) != 1 or len(new) != 1:
        return "listing_unavailable", None
    if old[0][1] != new[0][1] or old[0][6] != new[0][6] or not old[0][5] or not new[0][5]:
        return "listing_changed", None
    if not receipts:
        return "review_missing", None
    # Resolve the last decision before testing expiry or completeness. Never
    # fall back to an older, more favourable claim.
    latest = max(row.reviewed for row in receipts)
    active = [row for row in receipts if row.reviewed == latest]
    if len(active) != 1:
        return "review_conflict", None
    row = active[0]
    if row.issuer != new[0][1]:
        return "issuer_mismatch", None
    expiry = min(session.close, session.calendar_end, row.expires, row.source_expires, row.basis_expires)
    if cutoff >= expiry:
        return "review_expired", None
    if not row.complete or not row.start <= day <= row.through:
        return "review_incomplete", None
    return "covered", expiry


def _window(session, cutoff, intraday, deadline):
    """Intersect supported quotes with this one session and the evidence lifetime."""
    opening = max(session.opening, session.quote_open or session.opening)
    end = min(deadline, session.quote_close or session.close)
    if max(opening, cutoff) >= end:
        return "no_quote_window", None, None
    # A daily screen may look ahead to a scheduled opening. A pair of
    # quotes must already be in the supported interval at comparison.
    if intraday and cutoff < opening:
        return "quote_not_open", None, None
    return "covered", opening.isoformat(), end.isoformat()


def _encode(row):
    return [v.isoformat() if isinstance(v, date) else v for v in row]


def review_entries(evidence, *, cutoff=None, tickers=None):
    """Inspect the next session once for a screen or the active session for a quote."""
    source = evidence._source
    intraday = cutoff is not None
    when = cutoff if intraday else evidence.cutoff
    prior, day, calendar, issue = _session(evidence, when, intraday)
    names = dict.fromkeys(evidence.issuers if tickers is None else tickers)
    listings = defaultdict(lambda: ([], []))
    reviews, actions = defaultdict(list), defaultdict(list)
    if day is not None:
        for row in source.listings:
            if row[0] in names and row[2] <= when:
                for i, boundary in enumerate((prior, day)):
                    if boundary and row[3] <= boundary <= row[4]:
                        listings[row[0]][i].append(row[:7])
        for row in source.entry_reviews:
            if row.ticker in names and row.reviewed <= when:
                reviews[row.ticker].append(row)
        for ticker, issuer, event in source.actions:
            if (ticker in names and event["known_at"] <= when and event["ex_date"] == day):
                # The next supplied session is adjacent to the completed
                # session. Settlement observations are never announcements.
                terms = {k: event[k] for k in ("amount", "numerator", "denominator") if k in event}
                actions[ticker].append(dict(kind=event["kind"], issuer=issuer, ex_date=str(day),
                                            known_at=event["known_at"].isoformat(), **terms))

    context = ["entry-review-v2", source.profile["source_id"], source.exchange, source.zone.key,
               source.profile["calendar_id"], when.isoformat(), str(prior), str(day), _encode(calendar)]
    result = {}
    for name in names:
        events = sorted(actions[name], key=_digest)
        records = reviews[name]
        reason = issue
        opening = expiry = deadline = None
        if events:
            reason = "action_announced"
        elif not issue:
            session = source.calendar[day]
            reason, deadline = _coverage(day, when, listings[name], records, session)
            if deadline is not None:
                reason, opening, expiry = _window(session, when, intraday, deadline)
        status = "blocked" if events else "covered" if expiry else "unavailable"
        proof = [context, name, reason, events, sorted(_encode(r) for r in records),
                 [sorted(_encode(r) for r in group) for group in listings[name]]]
        result[name] = {"status": status, "reason": reason, "session": day.isoformat() if day else None,
                        "opens_at": opening, "coverage_expires_at": deadline.isoformat() if deadline else None,
                        "expires_at": expiry, "actions": events, "review_id": _digest(proof)}
    return result


def filter_entries(matches, required):
    """Summarize all otherwise matching names before awarding any slots."""
    covered, reasons, examples = [], Counter(), []
    for item in matches:
        row = item["current"]["entry_review"]
        if row and row["status"] == "covered":
            covered.append(item)
            continue
        reason = row["reason"] if row else "dated_evidence_required"
        reasons[reason] += 1
        if len(examples) < 5:
            examples.append({"ticker": item["ticker"], "reason": reason})
    return (covered if required else matches), {
        "required": required, "examined": len(matches), "covered": len(covered),
        "excluded": len(matches) - len(covered) if required else 0,
        "reasons": dict(reasons), "examples": examples, "trading_authority": False,
    }
