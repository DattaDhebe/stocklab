"""Extend a local evidence manifest without revising already observable history."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfoNotFoundError

from .arithmetic import checked_float
from .calendar_receipts import canonical, parse_inventory, parse_receipt
from .evidence import (
    _FIELDS,
    Evidence,
    _calendar,
    _clock,
    _Manifest,
    _require,
    _unique,
    _validate_structure,
)
from .stable_input import (
    file_identity,
    file_version,
    read_snapshot,
    verify_identities,
    verify_snapshots,
)

_LIMIT = 64 * 1024 * 1024


def _canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read(path):
    raw, receipt = read_snapshot(path, _LIMIT)
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_float=checked_float)
    _validate_structure(obj)
    return obj, receipt


def _profile(data):
    return _canonical({k: v for k, v in data.items() if k not in _FIELDS})


def _check_retry(output, content, sources):
    _require(not output.is_symlink() and output.is_file(),
             "Retry output must be an existing regular file")
    different = "Output contains different evidence. Choose a new file."
    changed = "Retry output changed during validation. Try again."

    def compare(before, mismatch):
        with output.open("rb") as existing:
            info = os.fstat(existing.fileno())
            _require(file_identity(info) == file_identity(before), changed)
            _require(info.st_size == len(content), mismatch)
            chunk = 64 * 1024
            for start in range(0, len(content), chunk):
                expected = content[start:start + chunk]
                _require(existing.read(len(expected)) == expected, mismatch)
            _require(not existing.read(1), mismatch)
            _require(file_version(os.fstat(existing.fileno())) == file_version(info), changed)
        _require(file_version(output.lstat()) == file_version(before), changed)

    try:
        before = output.lstat()
        compare(before, different)
    except OSError:
        raise ValueError(changed) from None
    verify_snapshots(sources)
    try:
        # A Windows rewrite can restore both size and modification time.
        compare(before, changed)
    except OSError:
        raise ValueError(changed) from None
    verify_identities(sources)


def _publish(output, content, sources):
    """Link a finished file without replacing a previous writer's result."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    output = Path(output)
    sources = tuple(sources)
    with NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            os.unlink(name)
            raise
    try:
        verify_snapshots(sources)
        os.link(name, output)
        return True
    except FileExistsError:
        _check_retry(output, content, sources)
        return False
    finally:
        os.unlink(name)


def _claim(group, row):
    """Compare equal instants across offsets while preserving the original record on disk."""
    normalized = dict(row)
    for key, value in row.items():
        if group == "sessions" and key == "calendar_received_at":
            normalized[key] = canonical(parse_receipt(value))
        elif group == "sessions" and key == "calendar_review":
            normalized[key] = parse_inventory(value).digest
        elif key.endswith("_at") or (group == "sessions" and
                                     key in {"open", "close", "decision", "quote_open", "quote_close"}):
            normalized[key] = _clock(value).isoformat()
    return _canonical(normalized)


def _identity(group, row):
    if group == "sessions":
        return row["date"]
    if group == "actions":
        return row["ticker"].upper(), row["ex_date"]
    return _claim(group, row)


def _supplement(group, prior, row):
    """Only previously missing action reviews and dividend settlements may arrive later."""
    if group == "sessions":
        fields = {"actions_reviewed_at"}
        if "actions_reviewed_at" not in prior or "actions_received_at" in prior:
            fields.add("actions_received_at")
    elif group == "actions" and prior["kind"] == "dividend" and row["kind"] == "dividend":
        fields = {"pay_date", "settled_at"}
        if "settled_at" not in prior or "settlement_reviewed_at" in prior:
            fields.add("settlement_reviewed_at")
    else:
        fields = set()
    changed = prior.keys() ^ row.keys()
    common = prior.keys() & row.keys()
    existing = _claim(group, {k: prior[k] for k in common})
    _require(changed <= fields and existing == _claim(group, {k: row[k] for k in common}),
             f"Conflicting {group} evidence")
    if row.keys() <= prior.keys():
        return False
    if group == "actions":
        _require("settled_at" in row, "Supply a dated action settlement")
    prior.update({key: row[key] for key in row.keys() - prior.keys()})
    return True


def _extend(data, batch, zone):
    _require(_profile(data) == _profile(batch), "Batch profile differs from the base profile")
    # A pending ex-date can conceal duplicate actions until a later replay reaches it.
    actions = data.get("actions", [])
    _require(len({_identity("actions", row) for row in actions}) == len(actions),
             "Ambiguous actions in the base history")
    for row in batch.get("actions", []):
        _require("settled_at" not in row or "pay_date" in row, "A settlement requires its payment date")
        _require("settlement_reviewed_at" not in row or "settled_at" in row,
                 "Supply the receipt with its dividend review")
    previous = None
    for row in batch.get("sessions", []):
        # Validate local clock offsets even if this row would collapse into an earlier one.
        day = next(iter(_calendar([row], zone)))
        _require(previous is None or previous <= day, "Batch sessions must be in date order")
        previous = day
    groups = {}
    updates = 0
    for key in _FIELDS:
        incoming = batch.get(key, [])
        if not incoming:
            continue
        rows = data.setdefault(key, [])
        seen = {_identity(key, row): row for row in rows}
        new = repeated = amended = 0
        for row in incoming:
            identity = _identity(key, row)
            if identity not in seen:
                row = row.copy()
                seen[identity] = row
                rows.append(row)
                new += 1
            elif key in ("sessions", "actions") and _supplement(key, seen[identity], row):
                amended += 1
            else:
                repeated += 1
        groups[key] = {"received": len(incoming), "new": new, "repeated": repeated}
        if amended:
            groups[key]["supplemented"] = amended
            updates += amended
    return groups, updates


def _gaps(evidence):
    indices = {evidence.benchmark, evidence.market_index, *evidence.sector_indices.values()} - {None}
    gaps = {}
    for key in sorted(indices | evidence.first.keys()):
        start = evidence.first.get(key, evidence.sessions[0])
        end = evidence._end.get(key, evidence.as_of)
        seen = evidence.received.get(key, {})
        groups = []
        previous = None
        for i, day in enumerate(evidence.sessions):
            if not start <= day <= end or day in seen:
                continue
            if previous != i - 1:
                groups.append({"first": day.isoformat(), "sessions": 0})
            groups[-1].update(last=day.isoformat(), sessions=groups[-1]["sessions"] + 1)
            previous = i
        if groups:
            gaps[key] = groups
    return gaps


def _latest(source):
    _require(source.calendar, "Supply completed sessions")
    return Evidence(source, next(reversed(source.calendar)), None)


def extend_evidence(base: Path, batch: Path, output: Path) -> dict:
    """Accept an overlapping or incremental local export with the same profile."""
    try:
        data, base_source = _read(base)
        incoming, batch_source = _read(batch)
        before = _latest(_Manifest(data))
        previous = before.input_id
        groups, updates = _extend(data, incoming, before._source.zone)
        source = _Manifest(data)
        # Entry checks have separate receipt IDs and do not enter the price
        # history digest. Protect every prior review, including superseded ones.
        added_reviews = set(source.entry_reviews).difference(before._source.entry_reviews)
        _require(all(row.reviewed > before.cutoff for row in added_reviews),
                 "Entry review would change an earlier decision. Check review times or fork the study.")
        _require(Evidence(source, before.as_of, None).input_id == previous,
                 "Batch would change an earlier decision. Check receipt times or fork the study.")
        latest = _latest(source)
        content = _canonical(data) + b"\n"
        _require(len(content) <= _LIMIT, "Combined evidence exceeds 64 MiB")
        report = {"format": 1, "base_id": base_source.sha256, "batch_id": batch_source.sha256,
                  "output_id": hashlib.sha256(content).hexdigest(), "groups": groups,
                  "previous_cutoff": before.cutoff.isoformat(), "previous_input_id": previous,
                  "health": latest.health(), "gaps": _gaps(latest)}
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid evidence field or date outside the calendar") from None
    written = _publish(output, content, (base_source, batch_source))
    return {**report, "written": written,
            "added": sum(g["new"] for g in groups.values()) if written else 0,
            "updated": updates if written else 0}
