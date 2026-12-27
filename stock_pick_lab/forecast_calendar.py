"""Inspect supplied opening dates separately from review terms and registered horizons."""

from datetime import timedelta
from itertools import islice

from .calendar_receipts import available_by, canonical
from .economics import HORIZON
from .evidence import EvidenceMarket, _day, _require
from .validation import _digest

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
            status, interval, canonical(receipt) if receipt and available_by(receipt, cutoff) else None)


def window_digest(market, index, *, through=None):
    """Bind decision-visible terms through the longest registered forecast window."""
    schedule = market.evidence._source.calendar
    decision = schedule[market.sessions[index]].decision
    length = HORIZON if through is None else max(_PERIODS.values())
    days = islice(schedule, index + 1, index + length + 1)
    return _digest([_row(day, schedule[day], decision) for day in days if through is None or day <= through])


def forecast_calendar(market, *, plan=None):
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
    registered = None
    scheduled = False
    if plan is not None:
        through = plan["horizon_calendar"]["through"] if "horizon_calendar" in plan else plan["last_exit"]
        registered = sum(str(day) <= through for day in days)
        offset = len(ev.sessions) - 1 - supplied.index(_day(plan["first_signal"]))
        scheduled = 0 <= offset < plan["cadence"] * plan["windows"] and offset % plan["cadence"] == 0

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
            "last_supplied_deadline_utc": deadline(length, include_past=True),
            "missing_with_followup": max(0, length + HORIZON - count),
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
    current = schedule[market.as_of]
    signal_review = ("unknown" if current.calendar_start is None else
                     "current" if current.valid_at(cutoff) else "unavailable")
    return {
        "kind": "forecast_calendar", "signal_date": str(market.as_of), "decision_utc": cutoff.isoformat(),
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
            "The optional follow-up counts five further dates for a separate study starting at maturity.",
        ],
    }


def unavailable(market, days, index):
    """An explicitly unusable direction window blocks a fresh reservation."""
    schedule = market.evidence._source.calendar
    decision = schedule[days[index]].decision
    return not schedule[days[index]].valid_at(decision) or any(
        _review(schedule[d], decision) in ("expired", "not_yet_known")
        for d in days[index + 1:index + HORIZON + 1])


def recording_step(market, days, dates, now, recorded):
    """Locate the next unexpired scheduled decision, without rolling a late signal to a later opening."""
    schedule = market.evidence._source.calendar
    for day, i in dates.items():
        if day < market.as_of or (day == market.as_of and recorded):
            continue
        deadline = schedule[days[i + 1]].opening - BUFFER
        decision = schedule[day].decision
        if max(now, decision) >= deadline:
            continue
        state = ("wait_for_decision" if now < decision else
                 "snapshot_required" if day == market.as_of else "refresh_evidence")
        if state == "snapshot_required" and unavailable(market, days, i):
            state = "calendar_unavailable"
        return {"state": state, "signal_date": str(day), "entry_date": str(days[i + 1]),
                "not_before_utc": decision.isoformat(), "complete_before_utc": deadline.isoformat()}
    return {"state": "schedule_exhausted", "signal_date": None, "entry_date": None,
            "not_before_utc": None, "complete_before_utc": None}
