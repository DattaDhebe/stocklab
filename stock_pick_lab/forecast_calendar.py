"""Inspect supplied opening dates separately from review terms and registered horizons."""

from datetime import timedelta
from itertools import islice
from pathlib import Path

from .calendar_receipts import available_by, canonical
from .calendar_worksheet import reconcile
from .economics import HORIZON
from .evidence import EvidenceMarket, _day, _require
from .validation import _digest, _read

BUFFER = timedelta(seconds=30)
_PERIODS = {"direction": HORIZON, "swing": 15, "positional": 90}


def _review(session, cutoff):
    if session.calendar_start is None:
        return "unknown"
    if session.calendar_start > cutoff:
        seen = session.calendar_received and available_by(session.calendar_received, cutoff)
        return "not_yet_known" if seen else "unknown"
    if not session.valid_at(session.opening) or not session.valid_at(session.decision):
        return "expired"
    return "current"


def _row(day, session, cutoff):
    status = _review(session, cutoff)
    receipt = session.calendar_received
    interval = ((session.calendar_start.isoformat(), session.calendar_end.isoformat())
                if status in ("current", "expired") else None)
    return (str(day), session.opening.isoformat(), session.close.isoformat(), session.decision.isoformat(),
            status, interval, canonical(receipt) if receipt and available_by(receipt, cutoff) else None,
            *session.review_terms(cutoff))


def window_digest(market, index, *, through=None):
    """Bind decision-visible terms through the longest registered forecast window."""
    schedule = market.evidence._source.calendar
    decision = schedule[market.sessions[index]].decision
    length = HORIZON if through is None else max(_PERIODS.values())
    days = islice(schedule, index + 1, index + length + 1)
    return _digest([_row(day, schedule[day], decision) for day in days if through is None or day <= through])


def _scheduled(plan, offset):
    return 0 <= offset < plan["cadence"] * plan["windows"] and offset % plan["cadence"] == 0


def _reviewed_windows(evidence, days, reviews, signal_review, plan, offset, registered):
    """Count overlapping prospective windows under the reviews visible at this decision.

    Scan backwards so one run length covers all horizons. An opening after a
    gap belongs to its own signal, never to the signal that preceded the gap.
    """
    schedule = evidence._source.calendar
    first, last = {}, {}
    counts = dict.fromkeys(_PERIODS, 0)
    horizons = _PERIODS if plan is None or "horizon_policy" in plan else {"direction": HORIZON}
    run = 0
    for i in reversed(range(len(days))):
        run = run + 1 if reviews[i] == "current" else 0
        if not run or (reviews[i - 1] if i else signal_review) != "current":
            continue
        if plan is not None and not _scheduled(plan, offset + i):
            continue
        signal = days[i - 1] if i else evidence.as_of
        if schedule[signal].decision >= schedule[days[i]].opening - BUFFER:
            continue
        for name, length in horizons.items():
            if run < length or (registered is not None and i + length > registered):
                continue
            counts[name] += 1
            first[name] = i
            last.setdefault(name, i)

    def describe(i, length):
        if i is None:
            return None
        signal = days[i - 1] if i else evidence.as_of
        opening = schedule[days[i]].opening
        return {
            "signal_date": str(signal), "decision_utc": schedule[signal].decision.isoformat(),
            "entry_date": str(days[i]), "open_utc": opening.isoformat(),
            "open_local": opening.astimezone(evidence._source.zone).isoformat(),
            "complete_before_utc": (opening - BUFFER).isoformat(), "terminal_date": str(days[i + length - 1]),
        }

    return {
        name: {"count": counts[name], "from_current_signal": first.get(name) == 0,
               "first": describe(first.get(name), length), "last": describe(last.get(name), length)}
        for name, length in _PERIODS.items()
    }


def load_worksheet(path):
    """Read a separate annual date worksheet. Never resolve paths inside it."""
    value = _read(Path(path), limit=1_000_000)
    _require(type(value) is dict, "Expected a calendar worksheet object")
    return value


def _followup(schedule, days, terminal):
    """A new signal at maturity needs time before the next supplied opening."""
    if terminal >= len(days):
        return None
    decision = schedule[days[terminal]].decision
    opening = schedule[days[terminal + 1]].opening if terminal + 1 < len(days) else None
    deadline = opening - BUFFER if opening else None
    return {
        "decision_utc": decision.isoformat(),
        **schedule[days[terminal]].history_clocks(),
        "next_open_utc": opening.isoformat() if opening else None,
        "complete_before_utc": deadline.isoformat() if deadline else None,
        "time_available": decision < deadline if deadline else None,
    }


def forecast_calendar(market, *, plan=None, worksheet=None):
    """Describe a single decision. Future prices, results and trading weekdays are never inferred."""
    _require(isinstance(market, EvidenceMarket) and market.as_of == market.sessions[-1]
             and market.evidence.cutoff == market.evidence.standard_decision,
             "Use a dated venue session at its scheduled decision")
    ev = market.evidence
    schedule = ev._source.calendar
    cutoff = ev.standard_decision
    supplied = list(schedule)
    days = supplied[len(ev.sessions):]
    count = len(days)
    rows = [_row(day, schedule[day], cutoff) for day in days]
    reviews = [row[4] for row in rows]
    known = next((i for i, review in enumerate(reviews) if review != "current"), count)
    current = schedule[market.as_of]
    signal_review = ("unknown" if current.calendar_start is None else
                     "current" if current.valid_at(cutoff) else "unavailable")
    registered = None
    offset = 0
    scheduled = False
    if plan is not None:
        through = plan["horizon_calendar"]["through"] if "horizon_calendar" in plan else plan["last_exit"]
        registered = sum(str(day) <= through for day in days)
        offset = len(ev.sessions) - 1 - supplied.index(_day(plan["first_signal"]))
        scheduled = _scheduled(plan, offset)
    reviewed = _reviewed_windows(ev, days, reviews, signal_review, plan, offset, registered)

    def deadline(n, *, include_past=False):
        dates = supplied if include_past else days
        return (schedule[dates[-n]].opening - BUFFER).isoformat() if len(dates) >= n else None

    horizons = {}
    for name, length in _PERIODS.items():
        invalid = any(r in ("not_yet_known", "expired") for r in reviews[:length])
        review = ("short" if count < length else "unavailable" if invalid else
                  "current" if known >= length else "unknown")
        horizons[name] = {
            "sessions": length, "missing_sessions": max(0, length - count),
            "terminal_date": str(days[length - 1]) if count >= length else None,
            "review": review, "last_deadline_utc": deadline(length),
            "reviewed_windows": reviewed[name],
            "last_supplied_deadline_utc": deadline(length, include_past=True),
            "missing_with_followup": max(0, length + HORIZON - count),
            "followup": _followup(schedule, days, length - 1),
            "last_deadline_with_followup_utc": deadline(length + HORIZON),
            "last_supplied_with_followup_utc": deadline(length + HORIZON, include_past=True),
            "registered": (scheduled and registered >= length and (name == "direction" or "horizon_policy" in plan)
                           if plan is not None else None),
        }
    entry = None
    if days:
        first = schedule[days[0]]
        entry = {"date": str(days[0]), "open_local": first.opening.astimezone(ev._source.zone).isoformat(),
                 "open_utc": first.opening.isoformat(), "complete_before_utc": (first.opening - BUFFER).isoformat(),
                 "decision_utc": first.decision.isoformat(), "review": reviews[0]}
    report = {
        "kind": "forecast_calendar", "signal_date": str(market.as_of), "decision_utc": cutoff.isoformat(),
        **current.history_clocks(),
        "planning_only": True,
        "exchange": ev.exchange, "timezone": ev._source.zone.key, "calendar_id": ev._source.profile["calendar_id"],
        "signal_review": signal_review,
        "calendar_digest": _digest([ev.input_id, rows]),
        "synthetic": ev.synthetic, "entry": entry, "supplied_sessions": count, "reviewed_sessions": known,
        "first_review_gap": {"date": str(days[known]), "reason": reviews[known]} if known < count else None,
        "registered_sessions": registered, "scheduled_signal": scheduled if plan else None, "horizons": horizons,
        "followup_sessions": HORIZON, "verified_calendar": False, "trading_authority": False,
        "limitations": [
            "Dates supplied by the venue file. A missing session cannot be detected from this file alone.",
            "Deadlines are exclusive calendar limits. They cannot authorize recording or prove calendar coverage.",
            ("Reviewed windows count possible starts from this decision, subject to any registered schedule. "
             "They may overlap and do not account for live time or previous reservations."),
            ("A separate signal at maturity needs five further dates and time before its own opening deadline. "
             "An interval between the two clocks cannot establish a valid review or timely submission."),
        ],
    }
    if worksheet is not None:
        report["worksheet"] = reconcile(worksheet, ev, report)
    return report


def unavailable(market, days, index, *, now=None):
    """Check a fixed direction window using only the review visible at its decision or earlier."""
    if index + HORIZON >= len(days):
        return True
    schedule = market.evidence._source.calendar
    decision = schedule[days[index]].decision
    cutoff = market.evidence.cutoff
    if now is not None:
        cutoff = min(cutoff, now)
    # A live clock ahead of the evidence never reveals later review terms.
    # For historical decisions use the original clock, even on a newer book.
    if decision <= cutoff:
        if not schedule[days[index]].valid_at(decision):
            return True
        cutoff = decision
        start = index + 1
    else:
        start = index
    return any(_review(schedule[d], cutoff) in ("expired", "not_yet_known")
               for d in days[start:index + HORIZON + 1])


def recording_windows(market, days, dates, step, plan):
    """Describe the remaining schedule at the next decision the live clock permits."""
    if step["signal_date"] is None:
        return None
    signal = _day(step["signal_date"])
    index = dates[signal]
    calendar = market.evidence._source.calendar
    end = _day(plan["horizon_calendar"]["through"] if "horizon_calendar" in plan else plan["last_exit"])
    available = len(days) - index - 1
    # This live view cannot extend any recorded window. A later calendar
    # can supply the dates needed for a separate signal at maturity.
    registered = sum(day <= end for day in days[index + 1:index + 1 + max(_PERIODS.values())])
    horizons = {}
    for name, length in _PERIODS.items():
        enabled = name == "direction" or "horizon_policy" in plan
        fits = enabled and registered >= length
        terminal = index + length
        horizons[name] = {
            "enabled": enabled, "sessions": length,
            "missing_registered": max(0, length - registered) if enabled else None,
            "terminal_date": str(days[terminal]) if fits else None,
            "missing_with_followup": max(0, length + HORIZON - available) if fits else None,
            "followup": _followup(calendar, days, terminal) if fits else None,
        }
    return {"signal_date": str(signal), "entry_date": step["entry_date"], "horizons": horizons}


def recording_step(market, days, dates, now, recorded):
    """Locate the next unexpired scheduled decision, without rolling a late signal to a later opening."""
    schedule = market.evidence._source.calendar
    for day, i in sorted(dates.items()):
        if day < market.as_of or (day == market.as_of and recorded):
            continue
        deadline = schedule[days[i + 1]].opening - BUFFER
        decision = schedule[day].decision
        if max(now, decision) >= deadline:
            continue
        state = ("wait_for_decision" if now < decision else
                 "snapshot_required" if day == market.as_of else "refresh_evidence")
        if unavailable(market, days, i, now=now):
            state = "calendar_unavailable"
        return {"state": state, "signal_date": str(day), "entry_date": str(days[i + 1]),
                **schedule[day].history_clocks(),
                "not_before_utc": decision.isoformat(), "complete_before_utc": deadline.isoformat()}
    return {"state": "schedule_exhausted", "signal_date": None, "entry_date": None,
            "not_before_utc": None, "complete_before_utc": None}
