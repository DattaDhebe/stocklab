"""Equity participation at the decision immediately before a historical signal."""

import re
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .arithmetic import research_arithmetic
from .data import _identity
from .evidence import (
    Evidence,
    EvidenceMarket,
    _day,
    _record_clock,
    _require,
    _source_id,
)
from .market_conditions import _SESSIONS, _breadth
from .validation import _digest

_KIND = "prior-breadth-gap-v1"
_COUNTS = ("population", "measured", "above_sma50", "above_sma200")
_FIELDS = {"kind", "signal_date", "as_of", "cutoff", "exchange", "timezone", "calendar_id", "lookback",
           "input_id", "synthetic", *_COUNTS, "excluded", "gap_pp", "feature", "digest"}
_EXCLUSIONS = {"listing_unknown", "ambiguous_listing", "listing_ineligible", "duplicate_issuer", "short_history",
               "corporate_action", "inactive_session", "history_gap"}


@research_arithmetic()
def _values(row):
    # Use a single common denominator. Neither the percentages nor the
    # displayed feature are inputs to the learner.
    delta = row["above_sma50"] - row["above_sma200"]
    n = row["measured"]
    units = Decimal(10 * delta) / n
    return float(Decimal(100 * delta) / n), max(Decimal(-4), min(Decimal(4), units))


def breadth_input(view: EvidenceMarket) -> dict:
    """Build a reproducible previous-session row without requiring an index quote."""
    _require(isinstance(view, EvidenceMarket) and len(view.sessions) > _SESSIONS
             and view.as_of == view.sessions[-1] == view.evidence.as_of and view.sessions == view.evidence.sessions,
             "Breadth needs a dated signal after 253 venue sessions")
    # Rebuild at the original clock, ignoring even a cached or revised view
    # of these dates from a later decision.
    source = view.evidence._source
    _require(tuple(d for d in source.calendar if d <= view.as_of) == view.sessions,
             "Signal and venue calendars differ")
    prior = Evidence(source, view.sessions[-2], None)
    _require(prior.calendar_current and not prior.calendar_history_gap(_SESSIONS),
             "Unavailable prior breadth calendar")
    _require(all(day in prior._inventory for day in prior.sessions[-_SESSIONS:]),
             "Missing action review for prior breadth")
    counts = _breadth(prior)
    _require(counts["measured"] > 0, "No eligible listings with 253 sessions for prior breadth")
    gap, value = _values(counts)
    row = {
        "kind": _KIND, "signal_date": str(view.as_of), "as_of": str(prior.as_of),
        "cutoff": prior.cutoff.isoformat(), "exchange": prior.exchange, "timezone": source.zone.key,
        "calendar_id": source.profile["calendar_id"], "lookback": _SESSIONS,
        "input_id": prior.input_id, "synthetic": prior.synthetic,
        **{key: counts[key] for key in _COUNTS}, "excluded": counts["excluded"],
        "gap_pp": gap, "feature": float(value),
    }
    return {**row, "digest": _digest(row)}


def feature(row: dict) -> Decimal:
    """Check a saved row and recompute its clipped exposure in ten-point units."""
    _require(type(row) is dict and row.keys() == _FIELDS and row["kind"] == _KIND
             and type(row["synthetic"]) is bool and type(row["lookback"]) is int and row["lookback"] == _SESSIONS,
             "Invalid prior breadth record")
    _require(all(type(row[k]) is str for k in ("signal_date", "as_of", "exchange", "timezone",
                                              "calendar_id", "input_id", "digest"))
             and re.fullmatch("[0-9a-f]{64}", row["input_id"])
             and _identity(row["exchange"], "X")[0] == row["exchange"] != "INDEX"
             and _source_id(row["calendar_id"])
             and re.fullmatch(r"[\w+-]+(?:/[\w+-]+)*", row["timezone"], re.ASCII)
             and row["timezone"] not in {"localtime", "posixrules"}, "Invalid prior breadth source")
    cutoff = _record_clock(row["cutoff"])
    try:
        local = cutoff.astimezone(ZoneInfo(row["timezone"])).date()
    except (ZoneInfoNotFoundError, OverflowError):
        raise ValueError("Unavailable prior breadth time zone or date") from None
    _require(cutoff.isoformat() == row["cutoff"] and local == _day(row["as_of"]) < _day(row["signal_date"]),
             "Invalid prior breadth clock")
    n, excluded = row["measured"], row["excluded"]
    _require(all(type(row[k]) is int for k in _COUNTS) and n > 0
             and 0 <= row["above_sma50"] <= n and 0 <= row["above_sma200"] <= n
             and type(excluded) is dict and excluded.keys() <= _EXCLUSIONS
             and all(type(count) is int and count > 0 for count in excluded.values())
             and row["population"] == n + sum(excluded.values()), "Inconsistent prior breadth counts")
    gap, value = _values(row)
    payload = dict(row)
    digest = payload.pop("digest")
    _require(type(row["gap_pp"]) is float and row["gap_pp"] == gap
             and type(row["feature"]) is float and row["feature"] == float(value) and digest == _digest(payload),
             "Changed prior breadth input")
    return value
