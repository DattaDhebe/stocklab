"""Check explicit local-date claims without extending a venue's session calendar."""

from calendar import isleap
from datetime import date, timedelta

from .calendar_receipts import document_receipts
from .evidence import _clock, _day, _require
from .validation import _digest


def _date(value):
    _require(type(value) is str, "Expected a worksheet date")
    return _day(value)


def _dates(values, year):
    _require(type(values) is list and len(values) <= 366, "Expected an annual date list")
    days = {_date(v) for v in values}
    _require(all(d.year == year for d in days) and list(map(str, sorted(days))) == values,
             "Supply unique dates in order within the declared year")
    return days


def _annual(row):
    year, weekdays = row["year"], row["weekdays"]
    _require(type(year) is int and 1 <= year <= 9999 and type(weekdays) is list and 1 <= len(weekdays) <= 7
             and all(type(n) is int and 1 <= n <= 7 for n in weekdays) and weekdays == sorted(set(weekdays)),
             "Expected a year and ordered ISO weekdays")
    closed, special, pending = (_dates(row[k], year) for k in ("closed", "special", "hours_pending"))
    _require(not (closed & special or (closed | special) & pending), "Conflicting annual exceptions")
    start = date(year, 1, 1)
    grid = (start + timedelta(days=i) for i in range(365 + isleap(year)))
    candidates = {d for d in grid if d.isoweekday() in weekdays} - closed - pending
    return candidates | special, pending


def _tables(sheet, receipts):
    notices, trades = sheet["years"], sheet["trade_dates"]
    _require(type(notices) is list and 1 <= len(notices) <= 96
             and type(trades) is list and len(trades) <= 366, "Expected annual notices and trade tables")
    documents = {source: digest for source, digest, _, _ in receipts}
    cited = set()

    def citation(row, fields):
        _require(type(row) is dict and row.keys() == fields and type(row["source_id"]) is str
                 and row["source_id"] in documents, "Invalid calendar table or missing citation")
        cited.add(row["source_id"])
        return documents[row["source_id"]]

    years, terms, editions = {}, {}, {}
    for row in notices:
        digest = citation(row, {"year", "source_id", "weekdays", "closed", "special", "hours_pending"})
        dates, pending = _annual(row)
        year = row["year"]
        facts = {k: v for k, v in row.items() if k != "source_id"}
        _require(terms.setdefault(year, facts) == facts, "Annual notices disagree")
        ids = editions.setdefault(year, set())
        _require(digest not in ids, "Repeated annual document")
        ids.add(digest)
        years[year] = dates, pending
    checked = set()
    spans = set()
    for row in trades:
        digest = citation(row, {"source_id", "from", "through", "dates"})
        start, end = _date(row["from"]), _date(row["through"])
        year = start.year
        _require(start <= end and year == end.year and year in years and digest not in editions[year]
                 and (digest, start, end) not in spans, "Use a separate trade table within one covered year")
        spans.add((digest, start, end))
        days = _dates(row["dates"], year)
        candidates, pending = years[year]
        _require(not any(start <= d <= end for d in pending)
                 and days == {d for d in candidates if start <= d <= end}, "Trade dates disagree with annual notice")
        checked.update(days)
    _require(cited == documents.keys(), "Uncited calendar document")
    return years, checked


def _check_history(calendar, cutoff, receipts):
    """Compare source identities only with reviews visible at this signal."""
    documents = {source: digest for source, digest, _, _ in receipts}
    sizes = {digest: size for _, digest, size, _ in receipts}
    seen = set()
    for session in calendar.values():
        if not session.calendar_documents or session.calendar_start > cutoff or session.review_digest in seen:
            continue
        seen.add(session.review_digest)
        for source, digest, size in session.calendar_documents:
            _require(documents.get(source, digest) == digest and sizes.get(digest, size) == size,
                     "Worksheet conflicts with a visible calendar document")


def _extension(last, years, required):
    """Stop at the first uncertainty. No calendar day can be silently skipped."""
    result = []
    while len(result) < required and last < date.max:
        last += timedelta(days=1)
        if last.year not in years or last in years[last.year][1]:
            return result, str(last)
        if last in years[last.year][0]:
            result.append(str(last))
    return result, None


def reconcile(sheet, evidence, report):
    """Compare supplied sessions first. Only project new dates beyond their end."""
    keys = {"version", "exchange", "timezone", "calendar_id", "assembled_at", "documents", "years", "trade_dates"}
    _require(type(sheet) is dict and sheet.keys() == keys and type(sheet["version"]) is int
             and sheet["version"] == 1 and all(sheet[k] == report[k] for k in ("exchange", "timezone", "calendar_id")),
             "Expected a version 1 worksheet for this venue, time zone and calendar")
    assembled = _clock(sheet["assembled_at"])
    _require(assembled <= evidence.cutoff, "Worksheet assembled after the decision")
    receipts = document_receipts(sheet["documents"], assembled)
    calendar = evidence._source.calendar
    _check_history(calendar, evidence.cutoff, receipts)
    years, checked = _tables(sheet, receipts)
    first, last = next(iter(calendar)), next(reversed(calendar))
    summaries, missing, extra, unresolved = [], [], [], []
    supplied = {}
    for d in calendar:
        supplied.setdefault(d.year, set()).add(d)
    for year, (candidates, pending) in sorted(years.items()):
        actual = supplied.get(year, set())
        expected = {d for d in candidates if first <= d <= last}
        missing.extend(map(str, sorted(expected - actual)))
        extra.extend(map(str, sorted(actual - expected - pending)))
        unresolved.extend(str(d) for d in sorted(pending) if first <= d <= last)
        summaries.append({"year": year, "matched_sessions": len(expected & actual),
                          "hours_pending": sorted(map(str, pending))})

    conflict = bool(missing or extra or unresolved)
    required = max(h["missing_with_followup"] for h in report["horizons"].values())
    dates, stop = ([], None) if conflict else _extension(last, years, required)

    def terminal(n):
        return dates[n - 1] if 0 < n <= len(dates) else None

    normalized = dict(sheet, assembled_at=assembled.isoformat(), documents=receipts,
                      years=sorted(sheet["years"], key=lambda r: (r["year"], r["source_id"])),
                      trade_dates=sorted(sheet["trade_dates"], key=lambda r: (r["from"], r["through"], r["source_id"])))
    return {
        "status": "conflict" if conflict else "review_required",
        "planning_only": True, "verified_calendar": False, "trading_authority": False,
        "digest": _digest([report["calendar_digest"], normalized]), "years": summaries,
        "unchecked_years": sorted(set(range(first.year, last.year + 1)) - years.keys()),
        "missing_dates": missing, "unexpected_sessions": extra, "unresolved_dates": unresolved,
        "trade_dates_checked": len(checked), "candidate_dates": dates, "stopped_at": stop,
        "candidates_in_trade_tables": sorted(set(dates) & set(map(str, checked))),
        "horizons": {name: {"missing_sessions": h["missing_sessions"],
                            "last_candidate": terminal(h["missing_sessions"]),
                            "last_with_followup": terminal(h["missing_with_followup"])}
                     for name, h in report["horizons"].items()},
        "limitations": ["Only supplied annual declarations and trade dates are compared.",
                        "Candidate dates have no hours and cannot create sessions or extend a review."],
    }
