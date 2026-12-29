"""Read-only study planning on supplied sessions and verified record sizes."""

from __future__ import annotations

from collections import Counter

from . import forecasts
from .economics import HORIZON
from .evidence import EvidenceMarket, _require
from .forecast_calendar import _PERIODS, _followup, forecast_calendar
from .forecast_calendar import unavailable as _calendar_blocks
from .forecast_codec import STORED_OVERHEAD
from .history import ForecastHistory
from .validation import _digest

_RECEIPT_BYTES = 2048  # Reserve the entire reader allowance, even for a small study.


def _amount(name, value, minimum=0):
    if value is not None:
        _require(type(value) is int and minimum <= value < 2**53, f"Invalid {name} assumption")


def _schedule(market, history, windows, cadence):
    """A proposed schedule starts after the supplied decision. A saved book keeps its original clock."""
    observed = len(market.sessions) - 1
    info = forecast_calendar(market)
    if history is None:
        _require(type(windows) is int and 1 <= windows <= 2000, "Choose 1 to 2000 proposed windows")
        cadence = 5 if cadence is None else cadence
        _require(type(cadence) is int and cadence in (1, 5), "Use a cadence of one or five sessions")
        return range(observed + 1, observed + 1 + windows * cadence, cadence), cadence, info
    _require(isinstance(history, ForecastHistory) and windows is cadence is None,
             "Use the schedule in the original book")
    history._check(market, observed)
    _require(history.forecast_calendar["calendar_digest"] == info["calendar_digest"],
             "The capacity forecast requires the original calendar")
    _require(not history._inventory.later_recordings, "Use evidence through the latest recorded signal")
    return history.planned_indexes, history._inventory.cadence, info


def _terminal_limits(indexes, days, history):
    limits = {HORIZON: min(indexes[-1] + HORIZON, len(days) - 1)}
    if history is None or history.horizon_models_id is not None:
        end = indexes[0] + history.horizon_calendar_sessions - 1 if history else len(days) - 1
        limits.update({h: min(end, len(days) - 1) for h in _PERIODS.values() if h != HORIZON})
    return limits


def _compressed_sizes(inventory, assumptions, stored_bytes):
    """Budget physical bytes separately without relaxing the original record limits."""
    if stored_bytes is not None:
        basis = "supplied"
    elif assumptions["reservation_basis"] == "observed_maximum":
        stored_bytes = inventory["largest_stored_bytes"]
        basis = "observed_maximum"
    else:
        stored_bytes = assumptions["reservation_bytes"] + STORED_OVERHEAD
        basis = "original_plus_overhead"
    _amount("stored bytes", stored_bytes, 1)
    ceiling = min(assumptions["reservation_bytes"], inventory["file_limit_bytes"])
    assumptions.update(reservation_encoding="gzip-v1", stored_bytes=stored_bytes, stored_basis=basis,
                       stored_limit_bytes=ceiling + STORED_OVERHEAD)


def _capture_sizes(assumptions, metadata, scratch):
    """Retain metadata alongside each payload, but reuse the capture workspace."""
    if metadata is None and scratch is None:
        return
    _amount("source metadata bytes", metadata)
    _amount("source scratch bytes", scratch)
    _require(assumptions["source_bytes"] is not None, "Supply the source size for capture estimates")
    required = assumptions["source_bytes"] + (metadata or 0) + (scratch or 0)
    _amount("source capture bytes", required)
    assumptions.update(source_metadata_bytes=metadata or 0, source_scratch_bytes=scratch or 0,
                       source_capture_bytes=required)


def _project(market, days, indexes, history, inventory, assumptions, limits):
    """Retain each new decision's source first. Prices can continue after the last feasible reservation."""
    current = len(market.sessions) - 1
    clock = history._inventory.checked if history else market.evidence.cutoff
    recorded = set(history._records) if history else set()
    calendar = market.evidence._source.calendar
    free, dedicated = assumptions["free_bytes"], assumptions["source_free_bytes"]
    rows, size = assumptions["candidate_rows"], assumptions["reservation_bytes"]
    stored = assumptions.get("stored_bytes", size)
    storage = stored + _RECEIPT_BYTES
    metadata = assumptions.get("source_metadata_bytes", 0)
    scratch = assumptions.get("source_scratch_bytes", 0)
    source = (assumptions["source_bytes"] or 0) + metadata
    source_peak = combined_peak = 0
    source_limit_date = shortfall = None
    future, missed, unavailable = set(), 0, 0
    for i in indexes:
        if i in recorded:
            continue
        if i + HORIZON >= len(days):
            unavailable += 1
        elif i < current or max(clock, calendar[days[i]].decision) >= forecasts._cutoff(market, days, i):
            missed += 1
        elif _calendar_blocks(market, days, i, now=clock):
            unavailable += 1
        else:
            future.add(i)

    # A newly appended date may supply a separate follow-up but it cannot
    # become a long-horizon terminal outside the original registration.
    def last_source(signals):
        final = max((i + h for i in signals for h, end in limits.items() if i + h <= end), default=-HORIZON)
        return min(len(days) - 1, final + HORIZON)

    last = last_source(recorded | future)
    accepted = set()
    through = current
    blocked, first_failure = [], None
    for i in range(current, last + 1):
        if i > last:
            break
        if i != current:
            room = free if dedicated is None else dedicated
            if room is not None and source + scratch > room:
                blocked.append("source_space" if source > room else "source_scratch_space")
                source_limit_date = str(days[i])
                shortfall = source + scratch - room
                first_failure = first_failure or source_limit_date
                break
            # All previous reservations remain. This session's temporary files
            # can be released before checking space for its reservation.
            source_peak = (i - current) * source + scratch
            combined_peak = source_peak + len(accepted) * storage
            if dedicated is not None:
                dedicated -= source
            elif free is not None:
                free -= source
            through = i
        if i not in future or blocked:
            continue
        if size > inventory["file_limit_bytes"]:
            blocked.append("file_limit")
        if "stored_limit_bytes" in assumptions and stored > assumptions["stored_limit_bytes"]:
            blocked.append("stored_file_limit")
        if rows * (len(accepted) + 1) > inventory["remaining_rows"]:
            blocked.append("row_limit")
        if size * (len(accepted) + 1) > inventory["remaining_bytes"]:
            blocked.append("byte_limit")
        if free is not None and storage > free:
            blocked.append("book_space")
        if blocked:
            first_failure = str(days[i])
            last = last_source(recorded | accepted)
            continue
        if free is not None:
            free -= storage
        accepted.add(i)

    extra = len(accepted)
    counts = {
        "planned": len(indexes), "recorded": len(recorded), "missed": missed,
        "unavailable_dates": unavailable, "additional": extra, "storage_shortfall_dates": len(future) - extra,
        "calendar_shortfall": max(0, indexes[-1] + HORIZON - (len(days) - 1)),
        "first_additional": str(days[min(accepted)]) if accepted else None,
        "last_additional": str(days[max(accepted)]) if accepted else None,
    }
    _require(sum(counts[k] for k in ("recorded", "missed", "unavailable_dates", "additional", "storage_shortfall_dates"))
             == len(indexes), "Inconsistent recording schedule")
    _amount("projected source growth", source * (through - current))
    projection = {
        "new_rows": rows * extra, "new_reservation_bytes": size * extra,
        "book_growth_bytes": storage * extra, "source_sessions": through - current,
        "source_growth_bytes": source * (through - current) if assumptions["source_bytes"] is not None else None,
        "source_through": str(days[through]), "blocked_by": blocked, "first_limit_date": first_failure,
        "remaining_free_bytes": free, "remaining_source_free_bytes": dedicated,
    }
    if "stored_bytes" in assumptions:
        projection["new_stored_bytes"] = stored * extra
    if "source_capture_bytes" in assumptions:
        # The last reservation can exceed the previous capture peak. In an
        # existing study, today's reservation needs no new source capture.
        combined_peak = max(combined_peak, projection["book_growth_bytes"] + projection["source_growth_bytes"])
        _amount("combined peak bytes", combined_peak)
        projection.update(source_metadata_growth_bytes=metadata * (through - current),
                          source_peak_bytes=source_peak, combined_peak_bytes=combined_peak,
                          source_limit_date=source_limit_date, source_shortfall_bytes=shortfall)
    return counts, projection, recorded | accepted, through


def _horizon(indexes, accepted, days, through, history, length, limits, calendar):
    if length not in limits:
        return None
    last = limits[length]
    counts = Counter()
    end, next_start = None, indexes[0]
    for i in indexes:
        disjoint = i >= next_start
        if disjoint:
            next_start = i + length
        if i not in accepted:
            continue
        terminal = i + length
        if terminal > last:
            counts["outside_calendar"] += 1
        elif terminal > through:
            counts["missing_source"] += 1
        else:
            end = days[terminal]
            counts["with_terminal"] += 1
            counts["disjoint_with_terminal"] += disjoint
            if terminal + HORIZON <= through:
                counts["with_followup"] += 1
                timely = _followup(calendar, days, terminal)["time_available"]
                counts["with_followup_time" if timely else "followup_too_late"] += 1
    return {
        "sessions": length, "proposed": history is None,
        "missing_sessions": max(0, indexes[-1] + length - last),
        "last_terminal_date": str(end) if end else None,
        **{k: counts[k] for k in ("with_terminal", "disjoint_with_terminal", "with_followup",
                                  "with_followup_time", "followup_too_late",
                                  "outside_calendar", "missing_source")},
    }


def forecast_capacity(market: EvidenceMarket, *, history: ForecastHistory | None = None,
                      windows: int | None = None, cadence: int | None = None,
                      candidate_rows: int | None = None, reservation_bytes: int | None = None,
                      stored_bytes: int | None = None, free_bytes: int | None = None,
                      source_bytes: int | None = None, source_free_bytes: int | None = None,
                      source_metadata_bytes: int | None = None, source_scratch_bytes: int | None = None) -> dict:
    """Count possible recording dates and terminal data dates, never outcomes or independent trials."""
    _require(isinstance(market, EvidenceMarket), "Supply dated market evidence")
    market = market.reproject()
    indexes, cadence, info = _schedule(market, history, windows, cadence)
    _amount("candidate rows", candidate_rows, 1)
    _amount("reservation bytes", reservation_bytes, 1)
    _amount("free bytes", free_bytes)
    _amount("source bytes", source_bytes, 1)
    _amount("separate source space", source_free_bytes)
    _require(source_free_bytes is None or source_bytes is not None,
             "Supply the source size when setting a separate source budget")
    book = history._inventory if history else None
    compressed = book.reservation_encoding == "gzip-v1" if book else stored_bytes is not None
    _require(stored_bytes is None or compressed, "Stored bytes require a proposed or compressed study")
    retained = book.stored_reservation_bytes if book else 0
    inventory = forecasts._capacity(book.rows if book else 0, book.reservation_bytes if book else 0,
                                    stored=retained if compressed else None)
    inventory.update(retained_bytes=book.retained_bytes if book else 0, largest_rows=book.largest_rows if book else 0,
                     largest_reservation_bytes=book.largest_bytes if book else 0)
    observed = len(market.candidates(len(market.sessions) - 1))
    population = max(inventory["largest_rows"], observed)
    _require(candidate_rows is None or candidate_rows >= population,
             "Count all observed candidates, including abstentions and exclusions")
    assumptions = {
        "candidate_rows": candidate_rows if candidate_rows is not None else population,
        "observed_rows": observed, "row_basis": "supplied" if candidate_rows is not None else "observed_maximum",
        "reservation_bytes": reservation_bytes or inventory["largest_reservation_bytes"] or inventory["file_limit_bytes"],
        "reservation_basis": ("supplied" if reservation_bytes is not None else
                              "observed_maximum" if inventory["largest_reservation_bytes"] else "file_limit"),
        "receipt_allowance_bytes": _RECEIPT_BYTES, "free_bytes": free_bytes, "source_bytes": source_bytes,
        "source_free_bytes": source_free_bytes, "separate_source_budget": source_free_bytes is not None,
    }
    if compressed:
        inventory["largest_stored_bytes"] = book.largest_stored_bytes if book else 0
        _compressed_sizes(inventory, assumptions, stored_bytes)
    _capture_sizes(assumptions, source_metadata_bytes, source_scratch_bytes)
    days = list(market.evidence._source.calendar)
    limits = _terminal_limits(indexes, days, history)
    schedule, projection, accepted, through = _project(market, days, indexes, history, inventory, assumptions, limits)
    horizons = {name: _horizon(indexes, accepted, days, through, history, length, limits,
                               market.evidence._source.calendar)
                for name, length in _PERIODS.items()}
    receipts = [(str(days[i]), digest) for i, (digest, _) in history._records.items()] if history else []
    report = {
        "kind": "forecast_capacity", "context": market.context(), "cadence": cadence,
        "study_id": history.study_id if history else None, "calendar_digest": info["calendar_digest"],
        "reservation_set_id": forecasts._reservation_set_id(history.study_id, receipts) if history else None,
        "clock_basis": "verified_book_startup" if history else "hypothetical_decision",
        "planning_only": True, "verified_accuracy": False, "trading_authority": False,
        "schedule": schedule, "inventory": inventory, "assumptions": assumptions,
        "projection": projection, "horizons": horizons, "reviewed_sessions": info["reviewed_sessions"],
        "limitations": [
            "Dates are upper bounds on calendar coverage. Future prices, reviews, entries and exits are unverified.",
            "The budget starts after the plan and existing files. Leave space for backups, temporary files and growth.",
            "Each future source is retained before a reservation. Omitted source sizes exclude price storage.",
            ("A separate signal at maturity requires five more sessions and time before the opening deadline. "
             "The clock check ignores later delays, reviews and registration. Windows may overlap."),
        ],
    }
    if compressed:
        report["limitations"].append(
            "Gzip affects disk space only. Future stored sizes may differ. Without a supplied size, use the "
            "largest observed gzip file or allow 65,536 extra bytes for a new original size estimate.")
    if "source_capture_bytes" in assumptions:
        report["limitations"].append(
            "Source growth includes retained metadata. Capture workspace is released before each reservation. "
            "Peaks count successful steps only. Keep space for backups and other temporary files separately.")
    return {**report, "projection_id": _digest(report)}
