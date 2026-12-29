"""Bind externally supplied probabilities to original screens before the eligible open."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import forecast_codec, validation
from .coverage import decision_coverage, decision_gap
from .economics import HORIZON
from .evidence import EvidenceMarket, _day, _record_clock, _require
from .forecast_calendar import BUFFER as _RESERVE
from .forecast_calendar import (
    forecast_calendar,
    recording_step,
    recording_windows,
    unavailable,
    window_digest,
)
from .horizons import HorizonAudit, configure, freeze_horizons
from .profit_reference import _read_profit_reference, check_profit_reference
from .snapshot import _check_economic_record, _encode, _record
from .stable_input import (
    publish_new,
    read_snapshot,
    verify_identities,
    verify_snapshots,
)
from .study import _calendar_rows, _hex, _load, _load_plan, _plan, _plan_bytes, _verify
from .validation import _LIMIT, _decode, _digest, _read

_PLAN = "plan.study.json"
_GZIP = "gzip-v1"
_VERSION = "fifth-close-direction-v1"
_SALE_FIELDS = ("profit_probability", "sale_rise_probability")
_WINDOW = timedelta(minutes=5)
_ROW_LIMIT = 1_200_000
_BYTE_LIMIT = 4_000_000_000
_BAD_INPUT = (KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError)


def _now():
    return datetime.now(UTC)


def _save(path, data, *, check=None):
    raw = _encode(data) + b"\n"
    _require(len(raw) <= _LIMIT, "Forecast file exceeds 16 MB")
    return _save_bytes(path, raw, check=check)


def _save_bytes(path, raw, *, check=None):
    digest = hashlib.sha256(raw).hexdigest()
    # Encoding, compression and exclusive creation can all consume the
    # remaining window. Avoid a deferred buffer flush on a failed clock check.
    if check:
        check()
    with open(path, "xb", buffering=0, opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        if check:
            check()
        if stream.write(raw) != len(raw):
            raise OSError("Incomplete forecast write")
        if check:
            check()
        os.fsync(stream.fileno())
    return digest


def _save_record(path, record, plan, *, check=None):
    if "reservation_encoding" not in plan:
        return _save(path, record, check=check), None
    raw = _encode(record) + b"\n"
    _require(len(raw) <= _LIMIT, "Forecast file exceeds 16 MB")
    stored = forecast_codec.compress(raw, limit=len(raw))
    original = hashlib.sha256(raw).hexdigest()
    digest = _save_bytes(path, stored, check=check)
    return digest, {"encoding": _GZIP, "stored_bytes": len(stored), "stored_sha256": digest,
                    "original_bytes": len(raw), "original_sha256": original}


def _spec(market, windows, model, trained, prior, capital, cadence, reference=None, joint=False, horizons=None,
          *, original_span=None, compress=False):
    _hex(model, 64)
    _require(type(cadence) is int and cadence in (1, HORIZON), "Expected a one or five session cadence")
    _require(type(trained) is date and trained <= market.as_of, "Training must finish by the base session")
    _require(type(prior) in (float, int) and 0 <= prior <= 1, "Invalid training rise rate")
    _require(type(joint) is bool and (not joint or reference is not None),
             "The joint comparison requires a profit reference and a boolean flag")
    plan = _plan(market, windows, capital, cadence=cadence)
    _require(type(compress) is bool, "Expected a boolean compression option")
    if compress:
        plan["reservation_encoding"] = _GZIP
    if reference is not None:
        plan.update(profit_reference=check_profit_reference(reference, market.as_of),
                    profit_policy="funded-top-three-above-prior-v1")
    if joint:
        plan["joint_policy"] = "top-three-above-prior-sale-half-ordered-v1"
    if horizons is not None:
        plan.update(configure(horizons, market.as_of, capital, market.evidence.currency))
        # A direction study can start with only five sessions after the
        # last signal. Later additions must not repair its longer schedule.
        last = 1 + (windows - 1) * cadence
        if original_span is not None:
            _require(type(original_span) is int and last + HORIZON <= original_span <= last + 90,
                     "Invalid original horizon calendar length")
        schedule = _calendar_rows(market, original_span or last + 90)
        plan["horizon_calendar"] = {"sessions": len(schedule), "through": schedule[-1][0],
                                    "sha256": _digest(schedule)}
    return {**plan, "primary": "calls", "experiment": _VERSION, "model_id": model,
            "trained_through": trained.isoformat(), "rise_prior": prior, "cadence": cadence,
            "minimum_score": .5, "funding": "independent_slots", "opening_buffer_seconds": 30,
            "capture_window_seconds": 300}


def prepare_forecasts(market: EvidenceMarket, book: Path, windows: int, model_id: str,
                      trained_through: date, prior: float, *, capital=100000.0, cadence=5,
                      profit_reference: Path | None = None, joint: bool = False,
                      horizon_models: Path | None = None, compress: bool = False) -> dict:
    """Create an exclusive directory for one frozen experiment."""
    _require(isinstance(market, EvidenceMarket), "Supply dated evidence")
    market = market.reproject()
    sources = market._publication_inputs()
    reference = horizons = None
    if profit_reference is not None:
        reference, receipt = _read_profit_reference(profit_reference, market.as_of)
        sources += (receipt,)
    if horizon_models is not None:
        model_bytes, receipt = read_snapshot(horizon_models, validation._LIMIT)
        horizons = _decode(model_bytes)
        _require(isinstance(horizons, dict), "Supply a frozen horizon model file")
        sources += (receipt,)
    plan = _spec(market, windows, model_id, trained_through, prior, capital, cadence, reference, joint, horizons,
                 compress=compress)
    book = Path(book)
    raw = _plan_bytes(plan, book)
    verify_snapshots(sources)
    book.mkdir(mode=0o700)
    publish_new(book / _PLAN, raw, sources)
    visible = {k: v for k, v in plan.items() if k != "horizon_models"}
    return {"plan": visible, "study_id": hashlib.sha256(raw).hexdigest(), "registered": False}


def _paths(book, day, plan=None):
    suffix = ".gz" if plan and "reservation_encoding" in plan else ""
    return book / f"{day}.reservation.json{suffix}", book / f"{day}.receipt.json"


def _capacity(rows, size, stored=None):
    _require(rows <= _ROW_LIMIT and size <= _BYTE_LIMIT, "Forecast book capacity exceeded")
    result = {"row_limit": _ROW_LIMIT, "used_rows": rows, "remaining_rows": _ROW_LIMIT - rows,
              "byte_limit": _BYTE_LIMIT, "used_bytes": size, "remaining_bytes": _BYTE_LIMIT - size,
              "file_limit_bytes": _LIMIT}
    if stored is not None:
        result["storage"] = {"encoding": _GZIP, "stored_bytes": stored, "original_bytes": size,
                             "saved_bytes": size - stored,
                             "savings_pct": round(100 * (size - stored) / size, 2) if size else None}
    return result


def _versions(paths):
    result = {}
    for path in paths:
        info = path.stat(follow_symlinks=False)
        result[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return result


def _storage(marker, physical):
    info = marker["storage"]
    _require(set(info) == {"encoding", "original_bytes", "original_sha256", "stored_bytes", "stored_sha256"}
             and info["encoding"] == _GZIP and type(info["original_bytes"]) is int
             and 0 < info["original_bytes"] <= _LIMIT and type(info["stored_bytes"]) is int
             and 0 < info["stored_bytes"] == physical <= info["original_bytes"] + forecast_codec.STORED_OVERHEAD,
             "Invalid compressed forecast inventory")
    for key in ("original_sha256", "stored_sha256"):
        _hex(info[key], 64)
    return info


def _receipt_count(marker, study_id, market, days, index, now, compressed):
    # Check the small inventory for accidental edits. Only replay verifies the body.
    day = days[index]
    checksum = marker.pop("receipt_sha256")
    fields = {"format", "study_id", "date", "candidate_rows", "forecast_sha256", "completed_utc"}
    if compressed:
        fields.add("storage")
    _require(set(marker) == fields and checksum == _digest(marker) and type(marker["format"]) is int
             and marker["format"] == (3 if compressed else 2),
             "Invalid forecast receipt inventory")
    _hex(marker["forecast_sha256"], 64)
    count = marker["candidate_rows"]
    completed = _record_clock(marker["completed_utc"])
    _require(type(count) is int and count >= 0 and marker["date"] == day.isoformat()
             and marker["study_id"] == study_id and market.evidence._source.calendar[day].decision <= completed <= now
             and completed < _cutoff(market, days, index), "Invalid forecast receipt inventory")
    return count


def _open_study(market, book, study_id, now):
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence file")
    market = market.reproject()
    _require(market.sessions[-1] == market.as_of
             and market.evidence.cutoff == market.evidence.standard_decision <= now,
             "Use the configured decision on a completed session")
    _require(book.is_dir() and not book.is_symlink(), "Choose an existing private forecast directory")
    plan_path = book / _PLAN
    _require(plan_path.is_file() and not plan_path.is_symlink(), "Missing original forecast plan")
    plan_version = _versions((plan_path,))[plan_path]
    plan, digest = _load_plan(plan_path)
    _require(digest == study_id, "Study ID differs from the pinned plan")
    base = market.sessions.index(_day(plan["through"]))
    prefix = market.at(base).market(market.min_turnover, selector=market.selector)
    expected = _spec(prefix, plan["windows"], plan["model_id"], _day(plan["trained_through"]),
                     plan["rise_prior"], plan["settings"]["capital"], plan["cadence"], plan.get("profit_reference"),
                     "joint_policy" in plan, plan.get("horizon_models"),
                     original_span=plan.get("horizon_calendar", {}).get("sessions"),
                     compress="reservation_encoding" in plan)
    _require(_encode(plan) == _encode(expected), "Study settings, input history or calendar changed")
    days = list(market.evidence._source.calendar)
    indexes = range(base + 1, base + 2 + (plan["windows"] - 1) * plan["cadence"], plan["cadence"])
    dates = {days[i]: i for i in indexes}
    allowed = {plan_path}
    for day in dates:
        allowed.update(_paths(book, day, plan))
    present = set(book.iterdir())
    _require(present <= allowed and all(p.is_file() and not p.is_symlink() for p in present),
             "Unexpected file in forecast directory")
    rows = size = stored = 0
    compressed = "reservation_encoding" in plan
    versions = _versions(present)
    _require(versions.get(plan_path) == plan_version, "Forecast plan changed during inspection")
    for day, index in dates.items():
        record, receipt = _paths(book, day, plan)
        _require((record in present) == (receipt in present), "Incomplete forecast record")
        if record not in present or day > market.as_of:
            continue
        # The small receipt lets the writer check capacity without reading years of
        # screens. Both readers reconstruct the receipt from the original rows.
        physical = versions[record][2]
        _require(physical > 0 and versions[receipt][2] > 0, "Empty forecast record or receipt")
        _require(versions[receipt][2] <= 2048 and (compressed or physical <= _LIMIT),
                 "Oversized forecast record or receipt")
        marker = _read(receipt, limit=2048)
        rows += _receipt_count(marker, study_id, market, days, index, now, compressed)
        stored += physical
        size += _storage(marker, physical)["original_bytes"] if compressed else physical
    return market, plan, days, dates, versions, _capacity(rows, size, stored if compressed else None)


def _unchanged(book, versions):
    _require(not book.is_symlink() and _versions(book.iterdir()) == versions,
             "Forecast directory changed during inspection")


def _confirm_writes(book, expected, hashes):
    # Check exact bytes only for the new pair. Prior files must retain their
    # original identities and the sentinel must still belong to this attempt.
    for path, digest in hashes.items():
        _require(path.is_file() and not path.is_symlink(), "Missing original forecast write")
        with path.open("rb") as stream:
            _require(hashlib.sha256(stream.read(_LIMIT + forecast_codec.STORED_OVERHEAD + 1)).hexdigest() == digest,
                     "Forecast file changed during recording")
    _unchanged(book, expected)


def _later_recording(book, dates, present, day, plan):
    return any(_paths(book, d, plan)[0] in present for d in dates if d > day)


def _reservation(market, plan, study_id, index, snapshot, request, started):
    from .shortlist import freeze_shortlists

    _check_economic_record(snapshot)
    day = market.sessions[index]
    session = market.evidence._source.calendar[day]
    stamp = snapshot["captured_utc"]
    _require(session.decision <= _record_clock(stamp) <= started
             and session.valid_at(session.decision), "Invalid capture time or calendar review")
    original = _record(market, day, stamp, 3, HORIZON, None, economic=True,
                       capital=plan["settings"]["capital"])
    _require(_encode(original) == _encode(snapshot), "Snapshot differs from original study inputs")
    rows = original["candidates"]
    reference = plan.get("profit_reference")
    fields = {"ticker", "issuer", "probability"}
    expected = {"format": 1, "date": day.isoformat(), "record_sha256": original["record_sha256"],
                "model_id": plan["model_id"]}
    if reference is not None:
        expected.update(format=2, profit_model_id=reference["model_id"])
        fields.update(_SALE_FIELDS)
    _require(set(request) == set(expected) | {"forecasts"} and
             _encode({k: request[k] for k in expected}) == _encode(expected),
             "Forecast request differs from this model or snapshot")
    supplied = request["forecasts"]
    _require(isinstance(supplied, list) and len(supplied) == len(rows),
             "Include every original candidate, even refusals")
    candidates = {r["ticker"]: r for r in rows}
    scores, profit_scores = {}, {}
    for item in supplied:
        _require(isinstance(item, dict) and set(item) == fields, "Unexpected forecast fields")
        ticker, p = item["ticker"], item["probability"]
        row = candidates.pop(ticker, None)
        _require(row and row["issuer"] == item["issuer"], "Duplicate, unknown or changed forecast listing")
        for name in fields - {"ticker", "issuer"}:
            value = item[name]
            _require(value is None or (type(value) in (int, float) and 0 <= value <= 1 and row["status"] == "WATCH"),
                     "Supply a finite probability for eligible listings only")
        if row["status"] == "WATCH":
            scores[ticker] = p
            if reference is not None:
                profit_scores[ticker] = {name: item[name] for name in _SALE_FIELDS}
    watch = [r for r in rows if r["status"] == "WATCH"]
    through = _day(plan["horizon_calendar"]["through"]) if "horizon_calendar" in plan else None
    result = {"format": expected["format"], "study_id": study_id, "date": day.isoformat(),
              "started_utc": started.isoformat(), "snapshot": original,
              "window_sha256": window_digest(market, index, through=through),
              "probabilities": scores, "shortlists": freeze_shortlists(watch, scores)}
    if "horizon_models" in plan:
        result["horizon_forecasts"] = freeze_horizons(plan["horizon_models"], watch, result["shortlists"]["rank"])
    if reference is not None:
        # Apply the test only to the original three. Do not promote the next rank.
        kept = [key for key in original["selected"]
                if (q := profit_scores[key]["profit_probability"]) is not None and q > reference["profit_prior"]]
        result.update(profit_scores=profit_scores, profit_shortlist=kept)
        if "joint_policy" in plan:
            from .funding import joint_verdict

            reasons = {key: joint_verdict(**profit_scores[key], profit_prior=reference["profit_prior"])
                       for key in original["selected"]}
            result.update(joint_verdicts=reasons, joint_shortlist=[k for k, v in reasons.items() if v == "kept"])
    return result


def _cutoff(market, days, index):
    return market.evidence._source.calendar[days[index + 1]].opening - _RESERVE


def _signal(market, days, index, now, recorded):
    day = days[index]
    deadline = _cutoff(market, days, index)
    if day > market.as_of:
        state = "scheduled"
    elif recorded:
        state = "recorded"
    else:
        state = "open" if now < deadline else "missed"
    return {"date": day.isoformat(), "decision_utc": market.evidence._source.calendar[day].decision.isoformat(),
            "complete_before_utc": deadline.isoformat(), "matures_on": days[index + HORIZON].isoformat(),
            "state": state}


def _deadline(market, days, index, captured, started, completed):
    _require(captured <= started <= completed <= captured + _WINDOW and completed < _cutoff(market, days, index),
             "Forecast missed its recording deadline")


def _marker(market, days, index, record, clock, storage=None):
    _deadline(market, days, index, _record_clock(record["snapshot"]["captured_utc"]),
              _record_clock(record["started_utc"]), clock)
    body = {"format": 2, "study_id": record["study_id"], "date": record["date"],
            "candidate_rows": len(record["snapshot"]["candidates"]),
            "forecast_sha256": _digest(record), "completed_utc": clock.isoformat()}
    if storage is not None:
        body.update(format=3, storage=storage)
    return {**body, "receipt_sha256": _digest(body)}


def _compressed_record(path, receipt):
    with path.open("rb") as stream:
        stored = stream.read(_LIMIT + forecast_codec.STORED_OVERHEAD + 1)
    storage = _storage(receipt, len(stored))
    _require(hashlib.sha256(stored).hexdigest() == storage["stored_sha256"], "Stored forecast changed")
    raw = forecast_codec.decompress(stored, limit=storage["original_bytes"])
    _require(len(raw) == storage["original_bytes"] and hashlib.sha256(raw).hexdigest() == storage["original_sha256"],
             "Original forecast changed")
    record = _decode(raw)
    _require(raw == _encode(record) + b"\n", "Expected canonical forecast bytes")
    return record, storage


def _checked(market, plan, study_id, days, index, paths, now):
    _require(not unavailable(market, days, index), "Unusable forecast calendar at original decision")
    receipt = _read(paths[1], limit=2048)
    if "reservation_encoding" in plan:
        record, storage = _compressed_record(paths[0], receipt)
    else:
        record, storage = _read(paths[0]), None
    _check_economic_record(record["snapshot"])
    completed = _record_clock(receipt["completed_utc"])
    _require(completed <= now, "Forecast completion is in the future")
    expected = _marker(market, days, index, record, completed, storage)
    _require(_encode(receipt) == _encode(expected), "Invalid forecast completion receipt")
    source = record["snapshot"]
    request = {"format": 1, "date": source["cutoff"], "record_sha256": source["record_sha256"],
               "model_id": plan["model_id"], "forecasts": []}
    if "profit_reference" in plan:
        request.update(format=2, profit_model_id=plan["profit_reference"]["model_id"])
    for row in source["candidates"]:
        key = row["ticker"]
        item = {"ticker": key, "issuer": row["issuer"], "probability": record["probabilities"].get(key)}
        if "profit_reference" in plan:
            for name in _SALE_FIELDS:
                item[name] = record["profit_scores"][key][name] if row["status"] == "WATCH" else None
        request["forecasts"].append(item)
    saved = _reservation(market, plan, study_id, index, source, request, _record_clock(record["started_utc"]))
    _require(_encode(saved) == _encode(record), "Changed forecast population, score or shortlist")
    return record, receipt


def _submission(market, plan, study_id, index, snapshot, forecasts, started):
    screen, capture = read_snapshot(snapshot, validation._LIMIT)
    scores, request = read_snapshot(forecasts, validation._LIMIT)
    record = _reservation(market, plan, study_id, index, _decode(screen), _decode(scores), started)
    return record, (*market._publication_inputs(), capture, request)


def forecast_status(market: EvidenceMarket, book: Path, study_id: str, *,
                    snapshot: Path | None = None, forecasts: Path | None = None) -> dict:
    """Inspect the schedule and receipt inventory without grading or reserving a signal."""
    now, book = _now(), Path(book)
    _require((snapshot is None) == (forecasts is None), "Supply snapshot and forecasts together")
    try:
        market, plan, days, dates, present, capacity = _open_study(market, book, study_id, now)
        current = upcoming = check = None
        pending, missed = [], []
        if snapshot is not None:
            _require(market.as_of in dates and _paths(book, market.as_of, plan)[0] not in present,
                     "Choose an unrecorded signal date")
            index = dates[market.as_of]
            record, sources = _submission(market, plan, study_id, index, snapshot, forecasts, now)
            expires = _record_clock(record["snapshot"]["captured_utc"]) + _WINDOW
            raw = _encode(record) + b"\n"
            size = len(raw)
            estimate = (len(forecast_codec.compress(raw, limit=_LIMIT))
                        if "reservation_encoding" in plan and size <= _LIMIT else None)
            # A later start can add the fractional part of started_utc.
            size_max = size + (0 if now.microsecond else len(".000000"))
            count = len(record["snapshot"]["candidates"])
        calendar = forecast_calendar(market, plan=plan)
        if snapshot is not None:
            verify_snapshots(sources)
        _unchanged(book, present)
        checked = _now()
        _require(checked >= now, "Reversed forecast inspection clock")
        for day, i in dates.items():
            signal = _signal(market, days, i, checked, _paths(book, day, plan)[0] in present)
            if day > market.as_of:
                upcoming = signal
                break
            if signal["state"] == "recorded" and days[i + HORIZON] > market.as_of:
                pending.append({"date": day.isoformat(), "matures_on": signal["matures_on"]})
            if signal["state"] == "missed":
                missed.append(day.isoformat())
            if day == market.as_of:
                current = signal
        if snapshot is not None:
            reasons = []
            if checked > expires:
                reasons.append("snapshot_expired")
            if checked >= _cutoff(market, days, index):
                reasons.append("opening_buffer")
            if unavailable(market, days, index):
                reasons.append("calendar_unavailable")
            if _later_recording(book, dates, present, market.as_of, plan):
                reasons.append("later_reservation")
            if size_max > _LIMIT:
                reasons.append("file_too_large")
            if count > capacity["remaining_rows"] or size_max > capacity["remaining_bytes"]:
                reasons.append("book_capacity")
            check = {"ready": not reasons, "blocked_by": reasons, "complete_by_utc": expires.isoformat(),
                     "reservation_bytes": size, "reservation_bytes_max": size_max, "candidate_rows": count}
            if estimate is not None:
                check["stored_bytes_estimate"] = estimate
            if "horizon_policy" in plan:
                check["horizon_listings"] = len(record["horizon_forecasts"])
        step = recording_step(market, days, dates, checked, current is not None and current["state"] == "recorded")
        return {"study_id": study_id, "as_of": market.as_of.isoformat(), "checked_utc": checked.isoformat(),
                "calendar": calendar,
                "recording": step, "recording_windows": recording_windows(market, days, dates, step, plan),
                **({"horizon_policy": plan["horizon_policy"]} if "horizon_policy" in plan else {}),
                "current": current, "next_signal": upcoming, "pending_outcomes": pending,
                "missed_dates": missed, "capacity": capacity, "preflight": check,
                "scope": "next_signal follows the evidence date. Use recording for the live clock. "
                         "No forecast has been graded or written."}
    except _BAD_INPUT:
        raise ValueError("Malformed forecast, snapshot or study") from None


def _write_reservation(market, days, index, plan, paths, present, record, started, sources):
    """Check one original recording window through each irreversible operation."""
    body, marker = paths
    pending = marker.with_suffix(".pending")
    captured = _record_clock(record["snapshot"]["captured_utc"])
    last = started
    state = "Preserve any incomplete reservation file."

    def check(*, full=False, inventory=None):
        nonlocal last
        try:
            if full:
                verify_snapshots(sources)
            if inventory is not None:
                _unchanged(body.parent, inventory)
            if not full or inventory is not None:
                verify_identities(sources)
            current = _now()
            _require(current >= last, "Reversed forecast recording clock")
            _deadline(market, days, index, captured, started, current)
        except ValueError as exc:
            raise ValueError(f"{str(exc).rstrip('.')}. {state}") from None
        last = current
        return current

    check(full=True, inventory=present)
    body_hash, storage = _save_record(body, record, plan, check=check)
    state = "The reservation file was written without a receipt."
    receipt = _marker(market, days, index, record, check(full=True), storage)

    # The pending marker keeps readers from grading a partially verified pair.
    check()
    pending.touch(mode=0o600, exist_ok=False)
    state = "The pending marker blocks grading. Preserve the interrupted files."
    check()
    expected = present | _versions((body, pending))
    receipt_hash = _save(marker, receipt, check=check)
    check()
    expected.update(_versions((marker,)))
    _confirm_writes(body.parent, expected, {body: body_hash, marker: receipt_hash})
    check(full=True, inventory=expected)
    pending.unlink()
    # Publication cannot be rolled back safely. An exact retry may only read it.
    state = "The reservation and receipt were published. Verify timing independently."
    check(full=True)
    return receipt, storage


def reserve_forecast(market: EvidenceMarket, book: Path, study_id: str,
                     snapshot: Path, forecasts: Path) -> dict:
    """Reserve each signal once. An identical completed retry reads the original marker."""
    started = _now()
    book = Path(book)
    try:
        market, plan, days, dates, present, capacity = _open_study(market, book, study_id, started)
        day = market.as_of
        _require(day in dates, "Signal date outside forecast schedule")
        paths = _paths(book, day, plan)
        reuse = paths[0] in present
        index = dates[day]
        if reuse:
            previous, receipt = _checked(market, plan, study_id, days, index, paths, started)
            started = _record_clock(previous["started_utc"])
        record, sources = _submission(market, plan, study_id, index, snapshot, forecasts, started)
        if reuse:
            _require(_encode(record) == _encode(previous), "Changed forecast for a reserved date")
            _unchanged(book, present)
            verify_snapshots(sources)
        else:
            _require(not _later_recording(book, dates, present, day, plan),
                     "Cannot insert a forecast before a later recording")
            _require(not unavailable(market, days, index), "Unusable forecast calendar at original decision")
            previous_storage = capacity.get("storage")
            capacity = _capacity(capacity["used_rows"] + len(record["snapshot"]["candidates"]),
                                 capacity["used_bytes"] + len(_encode(record)) + 1)
            receipt, storage = _write_reservation(market, days, index, plan, paths, present, record, started, sources)
            if storage is not None:
                capacity = _capacity(capacity["used_rows"], capacity["used_bytes"],
                                     previous_storage["stored_bytes"] + storage["stored_bytes"])
        return {"date": day.isoformat(), "study_id": study_id, "reservation_id": _digest(receipt),
                "recorded_utc": receipt["completed_utc"], "reused": reuse,
                "eligible": len(record["probabilities"]),
                "scored": sum(p is not None for p in record["probabilities"].values()),
                **({"horizon_listings": len(record["horizon_forecasts"])} if "horizon_policy" in plan else {}),
                **({"kept_for_funding": len(record["profit_shortlist"])} if "profit_reference" in plan else {}),
                **({"kept_for_joint": len(record["joint_shortlist"])} if "joint_policy" in plan else {}),
                "capacity": capacity, "verified_forward": False}
    except _BAD_INPUT:
        raise ValueError("Malformed forecast, snapshot or study") from None


def _witness(receipts, key_hex, study_id, calendar, plan, markers, now):
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise ValueError("Install the witness extra to check signed receipts") from None
    key = Ed25519PublicKey.from_public_bytes(_hex(key_hex, 64))
    data, receipt_id = _load(receipts)
    _require(set(data) == {"format", "study_id", "registration", "captures"}
             and data["study_id"] == study_id and isinstance(data["captures"], list),
             "Malformed or unrelated forecast receipts")
    registered = _verify(key, study_id, data["registration"], registration=True)
    _require(calendar[_day(plan["through"])].decision <= registered < calendar[_day(plan["first_signal"])].opening
             and registered <= now, "Missed registration deadline")
    seen = set()
    for signed in data["captures"]:
        day = signed["date"]
        _require(day in markers and day not in seen, "Unexpected or duplicate forecast receipt")
        marker, opening = markers[day]
        _require(signed["record_sha256"] == _digest(marker), "Witnessed a different forecast")
        observed = _verify(key, study_id, signed)
        _require(_record_clock(marker["completed_utc"]) <= observed < opening - _RESERVE and observed <= now,
                 "Witness outside forecast deadline")
        seen.add(day)
    _require(seen == markers.keys(), "Missing forecast witness receipt")
    return {"witness_key_id": hashlib.sha256(bytes.fromhex(key_hex)).hexdigest(),
            "witness_evidence_id": receipt_id}


def _reservation_set_id(study_id, markers):
    """Bind the plan to exact dated receipt digests, independent of later price corrections."""
    return _digest([study_id, sorted(markers)])


def review_forecasts(market: EvidenceMarket, book: Path, study_id: str, *,
                     receipts: Path | None = None, witness_key: str | None = None,
                     window_limit: int = 10, signal_date: date | None = None) -> dict:
    """Grade every elapsed signal. Missing files keep their place in the dated schedule."""
    from .forecast_windows import WindowAudit, WindowReceipt, check_review_calendar
    from .shortlist import audit_shortlists

    _require((receipts is None) == (witness_key is None), "Supply witness receipts and public key together")
    now, book = _now(), Path(book)
    try:
        market, plan, days, dates, present, capacity = _open_study(market, book, study_id, now)
        calendar = market.evidence._source.calendar
        schedule, markers, funding = {}, {}, {}
        windows = WindowAudit(market, days, markers, window_limit=window_limit, signal_date=signal_date)
        reference = plan.get("profit_reference")
        horizons = HorizonAudit(plan["horizon_policy"]) if "horizon_policy" in plan else None
        history, gaps, unrecorded = [], [], {}
        window_receipts = {}
        labels = {}
        mature = scheduled_rows = recorded_rows = 0
        for day, i in dates.items():
            if day > market.as_of:
                break
            paths = _paths(book, day, plan)
            signal = day.isoformat()
            finished = days[i + HORIZON] <= market.as_of
            mature += finished
            schedule[day] = None
            if reference is not None:
                funding[day] = None
            if paths[0] in present:
                record, marker = _checked(market, plan, study_id, days, i, paths, now)
                markers[signal] = marker, calendar[days[i + 1]].opening
                if horizons:
                    horizons.include(
                        record["horizon_forecasts"], len(market.sessions) - i - 1,
                        registered_sessions=(plan["horizon_calendar"]["sessions"] - 1
                                             - (i - dates[_day(plan["first_signal"])])),
                    )
                # Reuse ticker strings across dates without retaining complete snapshots.
                scores = {labels.setdefault(k, k): p for k, p in record["probabilities"].items()}
                schedule[day] = {"probabilities": scores, "shortlists": record["shortlists"]}
                if reference is not None:
                    funding[day] = {labels[k]: v for k, v in record["profit_scores"].items()}
                rows = record["snapshot"]["candidates"]
                recorded_rows += len(rows)
                identifier = _digest(marker)
                window_receipts[i] = WindowReceipt(identifier, marker["completed_utc"],
                                                   tuple(record["shortlists"]["calls"]),
                                                   sum(p is not None for p in scores.values()))
            else:
                rows = market.candidates(i)
                unrecorded[day] = _cutoff(market, days, i)
                identifier = None
            scheduled_rows += len(rows)
            selected = len(schedule[day]["shortlists"]["calls"]) if schedule[day] else None
            if gap := decision_gap(market, i, rows, selected):
                gaps.append(gap)
            history.append([signal, market.at(i).input_id, identifier, len(rows), finished])
        proof = (_witness(receipts, witness_key, study_id, calendar, plan, markers, now)
                 if receipts is not None else {})
        _require(recorded_rows == capacity["used_rows"], "Forecast inventory differs from recorded rows")
        _unchanged(book, present)
        # Reading a long book can consume the last seconds of a recording window.
        # Classify every denominator at the same instant after checking the receipts.
        checked = _now()
        _require(checked >= now, "Reversed forecast review clock")
        open_dates = [day for day, deadline in unrecorded.items() if checked < deadline]
        missed = [day.isoformat() for day, deadline in unrecorded.items() if checked >= deadline]
        results = audit_shortlists(market, schedule, capital=plan["settings"]["capital"],
                                   prior=plan["rise_prior"], open_dates=frozenset(open_dates), _windows=windows)
        window_audit = windows.report(results)
        if horizons:
            results["horizons"] = horizons.report(missed, open_dates)
        if reference is not None:
            from .funding import audit_funding

            trial = audit_funding(market, funding, capital=plan["settings"]["capital"],
                                  reference=reference, open_dates=frozenset(open_dates), joint="joint_policy" in plan)
            all_mature = mature == plan["windows"]
            if not all_mature:
                trial["blocked_by"].append("study_in_progress")
                if "joint" in trial:
                    trial["joint"]["blocked_by"].append("study_in_progress")
            results["funded_profit"] = {**trial, "reference": reference, "all_windows_mature": all_mature}
        _unchanged(book, present)
        if open_dates:
            finished = _now()
            _require(finished >= checked, "Reversed forecast review clock")
            _require(all(finished < unrecorded[day] for day in open_dates),
                     "Recording deadline crossed during grading. Retry the review.")
    except _BAD_INPUT:
        raise ValueError("Malformed forecast, receipt or study") from None
    limits = ["external_model_unverified", "charges_and_data_unverified", "outcomes_unwitnessed",
              "independent_time_and_custody_unverified"]
    if not proof:
        limits.append("no_external_witness")
    if reference is not None:
        limits.extend(["profit_reference_unverified", "external_profit_model_unverified"])
    if horizons:
        limits.extend(["horizon_models_unverified", "horizon_grading_disabled"])
    if market.synthetic:
        limits.append("synthetic_inputs")
    if len(schedule) != plan["windows"] or mature < len(schedule):
        limits.append("study_in_progress")
    if missed:
        limits.append("missing_reservations")
    if open_dates:
        limits.append("reservation_window_open")
    if gaps:
        limits.append("incomplete_decision_coverage")
    if any(case["changed"] for case in results["outcome_revisions"]["all"].values()):
        limits.append("revised_selection_outcomes")
    report = {
        **results, **proof, "kind": "reserved_forecast_audit", "context": market.context(),
        "implementation": plan["implementation"],
        "study_id": study_id, "model_id": plan["model_id"], "cadence": plan["cadence"],
        "window_audit": window_audit,
        "evidence_id": _digest([study_id, market.evidence.input_id, history, proof, results, window_audit["sha256"]]),
        "reservation_set_id": _reservation_set_id(study_id, [(day, _digest(m)) for day, (m, _) in markers.items()]),
        "primary": "disjoint.calls", "registration_witnessed": bool(proof),
        "witnessed": bool(proof and markers), "witnessed_dates": len(markers) if proof else 0,
        "limitations": limits,
        "planned_dates": plan["windows"], "elapsed_dates": len(schedule),
        "mature_dates": mature, "pending_dates": len(schedule) - mature, "recorded_dates": len(markers),
        "missed_dates": missed, "recorded_rows": recorded_rows, "scheduled_rows": scheduled_rows,
        "open_dates": [day.isoformat() for day in open_dates], "capacity": capacity,
        "decision_coverage": decision_coverage(len(schedule), gaps, open_dates={d.isoformat() for d in open_dates}),
        "automatic_promotion": False, "probability_available": False,
    }
    check_review_calendar(market, report, tuple(dates.values()), window_receipts, tuple(map(str, open_dates)))
    return report


def write_forecast_demo(output: Path, venue: str, *, funded=False, joint=False, stops=False, horizons=False,
                        replay=False, interrupted=False, compress=False, market_filter=False, slot_study=False,
                        bonus_replay=False, paired=False, participation=False, stop_fills=False) -> dict:
    """Create a complete fictional book. Accept only the built-in market generator."""
    from .demo import write_evidence_demo
    from .evidence import load_evidence
    from .study import _outside_forecast_book

    _require(type(stop_fills) is bool and not (stop_fills and (
        interrupted or market_filter or slot_study or bonus_replay or participation)),
        "Choose one fictional stop-fill study")
    paired = paired or stop_fills
    slot_study = slot_study or participation
    replay = replay or interrupted or market_filter or slot_study or bonus_replay or paired
    _require(not (replay and stops), "Choose one fictional study")
    horizons = horizons or replay
    joint = joint or stops
    funded = funded or joint
    folder = Path(output)
    _outside_forecast_book(folder)
    folder.mkdir(mode=0o700)
    evidence, book = folder / "demo.evidence.json", folder / "demo.forecast-book"
    if stops:
        from .stop_demo import write_stop_demo
        demo = write_stop_demo(evidence, venue)
        cadence, last_date = HORIZON, demo["as_of"]
    else:
        demo = write_evidence_demo(evidence, venue, interrupted=interrupted, market_filter=market_filter,
                                   slot_study=slot_study, bonus_replay=bonus_replay, paired=paired,
                                   stop_fills=stop_fills)
        cadence, last_date = HORIZON if paired else 1, demo["last_date"]
    market = load_evidence(evidence, _day(last_date)).market(selector="full")
    _require(market.evidence._source.profile["synthetic"] is True, "Expected built-in fictional evidence")
    days = market.sessions
    windows = demo["windows"] if stops else 8 if paired else 6
    delay = 90 if replay else HORIZON
    base = len(days) - 2 - (windows - 1) * cadence - delay
    cash_demo = {}
    if participation:
        from .demo import participation_panel
        path = folder / "demo.participation.json"
        # Keep the full calendar. Only the 25 prior sessions for each fictional signal need quotes.
        required = set(days[base - 24:base + windows])
        _save(path, participation_panel(market, include=required))
        cash_demo = {"participation_panel": str(path), "cash_from": str(days[base + 1]),
                     "release_before": str(days[base + 92])}
    training = market.at(base).market(selector="full")
    model = _digest(["fictional-slot-scores-v1"] if slot_study else ["fictional-alternating-scores-v1", 0.6, 0.4])
    if bonus_replay:
        model = _digest(["fictional-bonus-scores-v1", .75, .65])
    reference = None
    if funded:
        reference = folder / "demo.training.json"
        _save(reference, {
            "format": 1, "model_id": _digest(["fictional-joint-v1" if joint else "fictional-sale-scores-v1"]),
            "trained_through": str(days[base]),
            "dates": [{"date": str(days[base - 20]), "known_on": str(days[base - 15]),
                       "completed": 2, "wins": 1, "sale_rises": 1},
                      {"date": str(days[base - 10]), "known_on": str(days[base - 5]),
                       "completed": 10, "wins": 3, "sale_rises": 5}],
        })
    profiles = None
    if horizons:
        from .horizons import fictional_models
        profiles = folder / "demo.horizons.json"
        models = fictional_models(days[base])
        if paired:
            # Illustrate disagreement between a trend signal and a lower-volatility
            # signal. The example uses fixed fictional coefficients and no outcomes.
            for name, profile in models["models"].items():
                profile["sale_rise"] = [.65, 0., 0., 0., -.08, 0., 0.]
                profile["model_id"] = _digest(["fictional-volatility-v1", name, profile])
        _save(profiles, models)
    result = prepare_forecasts(training, book, windows, model, days[base], .5, cadence=cadence,
                               profit_reference=reference, joint=joint, horizon_models=profiles, compress=compress)
    plan, digest = _load_plan(book / _PLAN)
    _require(result["study_id"] == digest, "Fictional plan changed")
    for offset in range(windows):
        i = base + 1 + offset * cadence
        decision = market.at(i).cutoff
        snapshot = _record(market, days[i], decision.isoformat(), 3, HORIZON, None, economic=True)
        supplied = {"format": 1, "date": days[i].isoformat(), "model_id": model,
                    "record_sha256": snapshot["record_sha256"], "forecasts": []}
        if funded:
            supplied.update(format=2, profit_model_id=plan["profit_reference"]["model_id"])
        for j, row in enumerate(snapshot["candidates"]):
            probability = (.6, .4)[(offset + j) % 2] if row["status"] == "WATCH" else None
            if slot_study and probability is not None and row["ticker"].endswith((":SPL_PEAK", ":SPL_RIDGE")):
                probability = .7
            if bonus_replay and probability is not None:
                # One dated screen and five explicit abstentions isolate the interrupted position.
                probability = None if offset else .65 if row["ticker"] == demo["bonus_ticker"] else .75
            item = {"ticker": row["ticker"], "issuer": row["issuer"], "probability": probability}
            if funded:
                profit = sale = None
                if row["status"] == "WATCH":
                    if joint:
                        pairs = ((.45, .65), (.55, .35), (None, .65), (.7, .75), (.4, .65), (.55, .35))
                        profit, sale = pairs[(offset + j) % len(pairs)]
                    else:
                        profit = (.4, .55, None, .7)[(offset + j) % 4]
                        sale = (.65, .35)[(offset + j) % 2]
                item.update(profit_probability=profit, sale_rise_probability=sale)
            supplied["forecasts"].append(item)
        record = _reservation(market, plan, result["study_id"], i, snapshot, supplied, decision)
        path, receipt = _paths(book, days[i], plan)
        _, storage = _save_record(path, record, plan)
        _save(receipt, _marker(market, days, i, record, decision, storage))
    return {"synthetic": True, "study_id": result["study_id"], "as_of": last_date, **cash_demo,
            **({"gap_date": demo["gap_date"]} if interrupted else {}),
            **({"stop_sessions": demo["stop_sessions"]} if stop_fills else {}),
            **({"release_before": str(days[base + 1 + 5 * cadence])} if paired else {}),
            **({"first_signal": str(days[base + 1]), "last_signal": str(days[base + 1 + (windows - 1) * cadence]),
                "windows": windows} if replay else {}),
            **({"base": demo["base"], "windows": windows, "first_signal": demo["first_signal"],
                "holdout_start": demo["holdout_start"]} if stops else {}),
            **({"profit_reference": str(reference)} if funded else {}),
            **({"horizon_models": str(profiles)} if horizons else {}),
            "book": str(book), "evidence": str(evidence), "selector": "full",
            "notice": ("Fictional timestamps and a bonus issue without delivery evidence. No model was trained or validated."
                       if bonus_replay else "Fictional timestamps and alternating scores. No model was trained or validated."),
            **({k: demo[k] for k in ("bonus_ticker", "entry_date", "ex_date")} if bonus_replay else {})}
