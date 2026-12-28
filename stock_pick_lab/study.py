"""Precommit a five-session schedule and check externally witnessed economic captures."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path

from .archive import _review_archive
from .arithmetic import checked_float
from .calendar_receipts import available_by, canonical
from .economics import FUNDED_POLICY, HORIZON, POLICY, _terms
from .evidence import EvidenceMarket, _record_clock, _require
from .provenance import implementation_pin, require_implementation
from .snapshot import _encode, _unique

_STUDY_LIMIT = 2_000_000


def _calendar_rows(market, count):
    """Freeze only the available prefix of the prospective exchange schedule."""
    evidence = market.evidence
    schedule = []
    for day, session in evidence._source.calendar.items():
        if day <= market.as_of:
            continue
        known = session.calendar_start and session.calendar_start <= evidence.cutoff
        received = session.calendar_received
        schedule.append((day.isoformat(), session.opening.isoformat(), session.close.isoformat(),
                         session.decision.isoformat(), session.calendar_start.isoformat() if known else None,
                         session.calendar_end.isoformat() if known else None,
                         canonical(received) if received and available_by(received, evidence.cutoff) else None,
                         *session.review_terms(evidence.cutoff)))
        if len(schedule) == count:
            break
    return schedule


def _plan(market, windows, capital, *, cadence=HORIZON):
    _require(type(windows) is int and 1 <= windows <= 2000, "Choose 1 to 2000 windows")
    _require(isinstance(market, EvidenceMarket) and market.benchmark and market.cost_bps is not None,
             "Supply dated evidence, a benchmark and a local cost assumption")
    evidence = market.evidence
    _require(market.sessions[-1] == market.as_of and evidence.cutoff == evidence.standard_decision
             and evidence.cutoff <= datetime.now(UTC)
             and len(market.sessions) >= market.lookback,
             "Use a completed base session with full warmup and a standard decision time")
    terms = _terms(market, None, capital)
    count = 1 + (windows - 1) * cadence + HORIZON
    schedule = _calendar_rows(market, count)
    _require(len(schedule) == count, "Study requires a prospective calendar through the final exit")
    return {
        "format": 1, "through": market.as_of.isoformat(), "base_input_id": evidence.input_id,
        "implementation": implementation_pin(),
        "calendar_sha256": hashlib.sha256(_encode(schedule)).hexdigest(),
        "first_signal": schedule[0][0], "last_exit": schedule[-1][0], "windows": windows,
        "selection": market.policy, "execution": POLICY, "funding": FUNDED_POLICY, "primary": "top_3",
        **({"charges": terms.charges.profile()} if terms.charges else {}),
        "settings": {"exchange": market.exchange, "benchmark": market.benchmark,
                     "min_turnover": float(market.min_turnover), "capital": capital,
                     "limit": 3, "horizon": HORIZON, "cost_bps": market.cost_bps},
    }


def prepare_study(market: EvidenceMarket, output: Path, windows: int, capital=100000.0) -> dict:
    """Write a new plan and pin the historical prefix and expected sessions."""
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence file")
    plan = _plan(market.reproject(), windows, capital)
    raw = _plan_bytes(plan, output)
    with open(output, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as file:
        file.write(raw)
    return {"study_id": hashlib.sha256(raw).hexdigest(), "plan": plan, "registered": False}


def _parse_file(raw):
    _require(len(raw) <= _STUDY_LIMIT, "Study file exceeds 2 MB")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_float=checked_float)
    _require(isinstance(data, dict) and type(data.get("format")) is int and data["format"] == 1,
             "Expected a version 1 study file")
    return data


def _load(path):
    with Path(path).open("rb") as file:
        raw = file.read(_STUDY_LIMIT + 1)
    return _parse_file(raw), hashlib.sha256(raw).hexdigest()


def _outside_forecast_book(output: Path):
    """Any extra file or directory prevents the next forecast book review."""
    from .forecasts import _PLAN, _VERSION

    try:
        parent = Path(output).parent.resolve()
    except RuntimeError:
        raise ValueError("Cannot resolve the output directory") from None
    for folder in (parent, *parent.parents):
        path = folder / _PLAN
        if path.is_symlink() or not path.is_file():
            continue
        # A standalone study can use this filename too. Read the bounded
        # header without requiring a match to the currently installed build.
        try:
            plan, _ = _load(path)
        except (ValueError, RecursionError):
            continue
        if plan.get("experiment") == _VERSION:
            raise ValueError("Choose an output outside the forecast book")


def _plan_bytes(plan, destination):
    """Validate the exact bytes against the study reader before claiming a file or directory."""
    _outside_forecast_book(destination)
    raw = _encode(plan) + b"\n"
    restored = _parse_file(raw)
    require_implementation(restored)
    _require(_encode(restored) + b"\n" == raw, "Study would change on reload")
    return raw


def _load_plan(path):
    try:
        plan, digest = _load(path)
    except RecursionError:
        raise ValueError("Malformed study plan") from None
    require_implementation(plan)
    return plan, digest


def _hex(text, length):
    _require(isinstance(text, str) and len(text) == length and re.fullmatch("[a-f0-9]+", text),
             "Expected a lowercase hex digest, public key or signature")
    return bytes.fromhex(text)


def _verify(key, study_id, receipt, *, registration=False):
    from cryptography.exceptions import InvalidSignature

    fields = {"seen_utc", "signature"}
    if registration:
        body = "registration"
    else:
        fields.update(("date", "record_sha256"))
        _hex(receipt["record_sha256"], 64)
        body = f"capture/{receipt['date']}/{receipt['record_sha256']}"
    _require(set(receipt) == fields, "Unexpected receipt fields")
    time = receipt["seen_utc"]
    observed = _record_clock(time)
    message = f"stock-pick-lab/study-v1/{study_id}/{body}/{time}".encode("ascii")
    try:
        key.verify(_hex(receipt["signature"], 128), message)
    except InvalidSignature:
        raise ValueError("Invalid witness signature") from None
    return observed


def _check_receipts(key, study_id, receipts, report, market, indexes):
    _require(set(receipts) == {"format", "study_id", "registration", "captures"}
             and receipts["study_id"] == study_id and isinstance(receipts["captures"], list),
             "Receipts refer to a different study or have invalid fields")
    calendar = market.evidence._source.calendar
    days = market.sessions
    registered = _verify(key, study_id, receipts["registration"], registration=True)
    _require(calendar[days[indexes[0] - 1]].decision <= registered < calendar[days[indexes[0]]].opening,
             "Missed registration deadline")
    records = report["record_digests"]
    expected = {days[i].isoformat(): calendar[days[i + 1]].opening for i in indexes}
    _require(expected.keys() == records.keys(), "Study schedule differs from supplied decisions")
    seen = set()
    for receipt in receipts["captures"]:
        day = receipt["date"]
        _require(day in expected and day not in seen and records[day] == receipt["record_sha256"],
                 "Duplicate, unexpected or mismatched capture receipt")
        clock = _verify(key, study_id, receipt)
        captured = _record_clock(report["record_clocks"][day])
        _require(captured <= clock < expected[day], "Capture receipt outside its deadline")
        seen.add(day)
    _require(seen == expected.keys(), "Missing capture receipt")


def review_study(market: EvidenceMarket, study: Path, receipts: Path, snapshots: list[Path],
                 study_id: str, witness_key: str) -> dict:
    """Validate a completed schedule. Neither data custody nor trusted time is inferred."""
    plan, digest = _load_plan(study)
    _require(digest == study_id, "Pinned study ID differs from supplied study")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise ValueError("Install the witness extra to check signed receipts") from None
    try:
        key = Ed25519PublicKey.from_public_bytes(_hex(witness_key, 64))
        _require(isinstance(market, EvidenceMarket), "Supply a dated evidence file")
        market = market.reproject()
        start = market.sessions.index(date.fromisoformat(plan["through"]))
        base = market.at(start).market(market.min_turnover, selector=market.selector)
        expected = _plan(base, plan["windows"], plan["settings"]["capital"])
        _require(_encode(plan) == _encode(expected), "Changed study inputs, policy or calendar")
        _require(len(snapshots) == plan["windows"], "Supply every scheduled study snapshot")
        end = start + 1 + HORIZON * plan["windows"]
        _require(end == len(market.sessions) - 1 and market.as_of == market.sessions[-1]
                 and market.evidence.cutoff == market.evidence.standard_decision
                 and market.evidence.cutoff <= datetime.now(UTC), "Use the planned last exit as the cutoff")
        indexes = range(start + 1, end, HORIZON)
        report = _review_archive(market, snapshots, scheduled=True, due_dates=True)
        _require(report["settings"] == expected["settings"], "Changed study settings")
        _check_receipts(key, digest, _load(receipts)[0], report, market, indexes)
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError, IndexError):
        raise ValueError("Malformed study or witness receipt") from None
    limits = ["independent_time_and_custody_unverified", "feed_and_charges_unverified",
              "outcome_data_unwitnessed", "other_trials_unknown"]
    if market.synthetic:
        limits.append("synthetic_inputs")
    if report["decision_coverage"]["dates_with_gaps"]:
        limits.append("incomplete_decision_coverage")
    for scenario in ("normal", "doubled"):
        comparison = report["schedule_comparison"][scenario]
        for prefix, view in ((scenario, comparison), (scenario + "_due", report["due_date_comparison"][scenario])):
            if view["top_3"]["unresolved"]:
                limits.append(f"{prefix}_incomplete_outcomes")
            if view["eligible_pool"]["unresolved"]:
                limits.append(f"{prefix}_incomplete_controls")
            if view["benchmark"]["total_return_pct"] is None:
                limits.append(f"{prefix}_incomplete_benchmark")
        if comparison["shared_cash"]["ending_cash"] is None:
            limits.append(f"{scenario}_unknown_funding")
    if not report["normal"]["picks"]["completed"]:
        limits.append("no_completed_fills")
    return {**report, "kind": "witnessed_snapshot_audit", "study_id": digest,
            "witnessed_decisions": len(indexes), "limitations": limits,
            "witness_key_id": hashlib.sha256(bytes.fromhex(witness_key)).hexdigest(),
            "warnings": [*report["warnings"],
                         "Verify the witness, public key, time source, data and plan independently."]}
