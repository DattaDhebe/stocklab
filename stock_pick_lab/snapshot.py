"""Local, reproducible screen records. Checksums cannot establish capture time."""

import hashlib
import json
import os
from copy import copy
from datetime import UTC, date, datetime
from itertools import islice
from pathlib import Path

from .arithmetic import checked_float, research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import capture_choices, evaluate_choices
from .evidence import EvidenceMarket, _record_clock
from .provenance import ReplayVersionError, implementation_pin, require_implementation
from .replay import _Book, _fee, _matched, _pct, _trade
from .research import Market

_NOTICE = ("Local timestamps and checksums cannot prove that a screen preceded its outcomes. "
           "This is a hypothetical replay, with no verified prediction accuracy.")


def _encode(value: object) -> bytes:
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _execution_calendar(market, index, horizon, count):
    """Keep the supplied session boundaries fixed while allowing an incomplete schedule to grow."""
    calendar = market.evidence._source.calendar
    future = list(islice(calendar.items(), index + 1, index + 1 + horizon))
    if count is None:
        count = len(future)
    if type(count) is not int or not 0 <= count <= len(future):
        raise ValueError("Invalid or shortened execution calendar")
    # Only inventories already reviewed by the original signal are observable.
    cutoff = calendar[market.sessions[index]].decision
    clocks = [(str(day), s.opening.isoformat(), s.close.isoformat(), s.decision.isoformat(), *s.review_terms(cutoff))
              for day, s in future[:count]]
    return {"sessions": count, "through": clocks[-1][0] if clocks else None,
            "sha256": hashlib.sha256(_encode(clocks)).hexdigest()}


def _record(market: Market, cutoff: date, stamp: str, limit: int, horizon: int,
            cost_bps: float | None, *, economic=False, capital=100000.0, calendar_sessions=None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer from 1 to 50")
    if type(horizon) is not int or not 1 <= horizon <= 252:
        raise ValueError("horizon must be an integer from 1 to 252")
    if economic and horizon != 5:
        raise ValueError("Economic captures require exactly five sessions")
    if not economic and hasattr(market, "evidence"):
        raise ValueError("Choose --policy economic for a dated evidence manifest")
    if not economic and (type(cost_bps) not in (int, float) or not 0 <= cost_bps <= 1000):
        raise ValueError("cost_bps must be a number from 0 to 1000")
    if cutoff not in market.sessions:
        raise ValueError("The saved cutoff must be an observed exchange session in this dataset")
    index = market.sessions.index(cutoff)
    rows = market.candidates(index)
    watch = [r["ticker"] for r in rows if r["status"] == "WATCH"]
    record = {
        "format": 2 if economic else 1, "policy": market.policy,
        "cutoff": cutoff.isoformat(), "captured_utc": stamp,
        "settings": {"exchange": market.exchange, "benchmark": market.benchmark,
                     "min_turnover": float(market.min_turnover), "limit": limit,
                     "horizon": horizon, "cost_bps": cost_bps},
        "input_sha256": market.input_digest(cutoff), "selected": watch[:limit],
        "watch_count": len(watch), "excluded_count": len(rows) - len(watch),
        "candidates": rows, "notice": _NOTICE,
    }
    if economic:
        record["implementation"] = implementation_pin()
        if isinstance(market, EvidenceMarket):
            record["execution_calendar"] = _execution_calendar(market, index, horizon, calendar_sessions)
        record["choices"] = capture_choices(market, limit, cost_bps, capital, index=index)
        record["settings"].update(capital=capital, cost_bps=record["choices"]["cost_bps"])
    else:
        record["settings"]["cost_bps"] = float(cost_bps)
    record["record_sha256"] = hashlib.sha256(_encode(record)).hexdigest()
    return record


def _capture_timing(market, record):
    """Compare the declared clock only to sessions bound by the original record."""
    captured = _record_clock(record["captured_utc"])
    opening = terminal = None
    count = record.get("execution_calendar", {}).get("sessions", 0)
    if count:
        start = market.sessions.index(date.fromisoformat(record["cutoff"])) + 1
        # A pending screen can have future calendar entries beyond market.sessions.
        future = list(islice(market.evidence._source.calendar.values(), start, start + count))
        opening = future[0].opening
        if count == record["settings"]["horizon"]:
            terminal = future[-1].decision
    return {
        "status": "unknown" if opening is None else "before_open" if captured < opening else "at_or_after_open",
        "captured_utc": captured.isoformat(),
        "next_open_utc": opening.isoformat() if opening else None,
        "horizon_decision_utc": terminal.isoformat() if terminal else None,
        "at_or_after_horizon": captured >= terminal if terminal else None,
    }


def _summary(market: Market, record: dict) -> dict:
    return {"context": market.context(), "capture_timing": _capture_timing(market, record),
            **{k: v for k, v in record.items() if k != "candidates"}}


def _check_capture_clock(market, day, captured):
    if hasattr(market, "evidence"):
        evidence = market.evidence if day == market.as_of else market.at(market.sessions.index(day))
        if evidence.cutoff != evidence.standard_decision:
            raise ValueError("Capture requires the recorded calendar decision time")
        if captured < evidence.cutoff:
            raise ValueError("Capture clock precedes the calendar decision")
    elif day > captured.date():
        # Daily CSV has no exchange clock. We can check only the UTC calendar date.
        raise ValueError("Capture clock precedes the CSV session date in UTC")


def _snapshot_view(market: Market) -> Market:
    """Rebuild derived data and identifiers from the same inputs used for valuation."""
    if isinstance(market, EvidenceMarket):
        return market.reproject()
    # CSV series are the inputs. Preserve the caller's venue terms and
    # discard only the cached identifier for a potentially earlier revision.
    view = copy(market)
    if hasattr(view, "_input_id"):
        del view._input_id
    return view


def capture(market: Market, output: Path, limit: int = 3, horizon: int = 5,
            cost_bps: float | None = None, *, economic=False, capital=100000.0) -> dict:
    """Write a new private file. Never overwrite a previous screen."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    market = _snapshot_view(market)
    captured = datetime.now(UTC)
    _check_capture_clock(market, market.as_of, captured)
    if not economic and cost_bps is None:
        cost_bps = 20.0
    record = _record(market, market.as_of, captured.isoformat(), limit, horizon, cost_bps,
                     economic=economic, capital=capital)

    def private(path, flags):
        return os.open(path, flags, 0o600)

    summary = {"status": "captured", "output": str(output), **_summary(market, record)}
    if economic:
        from .validation import _LIMIT

        # A single LF counts toward the forecast reader's limit on every platform.
        raw = _encode(record) + b"\n"
        with open(output, "xb", opener=private) as file:
            file.write(raw)
        summary["forecast_input"] = {
            "bytes": len(raw), "limit_bytes": _LIMIT, "within_limit": len(raw) <= _LIMIT}
    else:
        text = json.dumps(record, indent=2, allow_nan=False) + "\n"
        with open(output, "x", encoding="utf-8", opener=private) as file:
            file.write(text)
    return summary


def _unique(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate snapshot field")
    return obj


def _check_economic_record(record: dict) -> None:
    require_implementation(record)
    require_implementation(record.get("choices"))


def _verified_snapshot(market: Market, snapshot: Path) -> dict:
    """Reconstruct the original cross section before looking at any later outcomes."""
    now = datetime.now(UTC)
    if hasattr(market, "evidence"):
        # A holiday uses the preceding decision, which may already be past
        # even when the requested exchange-local review date is still ahead.
        if market.as_of > now.astimezone(market.evidence._source.zone).date():
            raise ValueError("Evaluation clock precedes the local valuation date")
        if market.evidence.cutoff > now:
            raise ValueError("Evaluation clock precedes the valuation cutoff")
    elif market.as_of > now.date():
        raise ValueError("Evaluation clock precedes the CSV valuation date in UTC")
    try:
        saved = json.loads(Path(snapshot).read_text(encoding="utf-8"), object_pairs_hook=_unique,
                           parse_float=checked_float)
        calendar_sessions = None
        if saved["format"] == 2:
            _check_economic_record(saved)
            if isinstance(market, EvidenceMarket):
                scope = saved.get("execution_calendar")
                if not isinstance(scope, dict) or type(scope.get("sessions")) is not int:
                    raise ValueError("Missing original execution calendar. Use the original release.")
                calendar_sessions = scope["sessions"]
        settings = saved["settings"]
        cutoff = date.fromisoformat(saved["cutoff"])
        stamp = saved["captured_utc"]
        captured = _record_clock(stamp)
        if captured > now:
            raise ValueError("Evaluation clock precedes capture")
        _check_capture_clock(market, cutoff, captured)
        expected = _record(market, cutoff, stamp, settings["limit"], settings["horizon"],
                           settings["cost_bps"], economic=saved["format"] == 2,
                           capital=settings.get("capital", 100000.0), calendar_sessions=calendar_sessions)
        matches = _encode(expected) == _encode(saved)
    except ReplayVersionError:
        raise
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError, AttributeError) as exc:
        raise ValueError(f"Invalid snapshot or missing cutoff: {exc}") from None
    if not matches:
        raise ValueError("Snapshot, input history, policy or settings changed. Use the original inputs.")
    return expected


@research_arithmetic()
def _economic_diagnostics(market, record, period, grade):
    """Use the original candidate list and the archive's one-date comparison rules."""
    from .archive import _Comparison

    day = date.fromisoformat(record["cutoff"])
    rows, settings = record["candidates"], record["settings"]
    gap = decision_gap(market, market.sessions.index(day), rows, len(record["selected"]))
    pending = grade["status"] == "pending"
    blockers = []
    warnings = [
        ("One local screen cannot establish forward accuracy. Wins count positive net results among "
         "completed simulated fills. Unresolved outcomes can bias that rate."),
        "Independent slots only. Correlated fills can make Wilson intervals too narrow.",
    ]
    if pending:
        blockers.append("pending_horizon")
    if gap:
        blockers.append("incomplete_decision_coverage")
        warnings.append("Missing inputs at the original decision could have changed selections or abstentions.")
    if not market.benchmark:
        blockers.append("benchmark_not_configured")
    if settings["cost_bps"] is None:
        blockers.append("missing_cost_assumptions")

    benchmark = {"ticker": market.benchmark}
    scenarios = {}
    watch = [row for row in rows if row["status"] == "WATCH"]
    for name, multiplier in (("normal", 1), ("doubled", 2)):
        benchmark[name] = "pending" if market.benchmark else "not_configured"
        if pending:
            scenarios[name] = None
            continue
        comparison = _Comparison(market, settings, multiplier)
        comparison.score(market, day, period, watch, grade["outcomes"])
        comparison.terms.check(market, settings["cost_bps"], settings["capital"])
        case = scenarios[name] = comparison.report(0, 0, market.benchmark)
        if market.benchmark:
            # A known index can still have no matched return if a pick is unresolved.
            available = comparison.benchmark[0] is not None
            benchmark[name] = "available" if available else "unavailable"
            if not available:
                blockers.append(name + "_incomplete_benchmark")
        if case["picks"]["unresolved"]:
            blockers.append(name + "_incomplete_outcomes")
        if case["eligible_pool"]["unresolved"]:
            blockers.append(name + "_incomplete_controls")
        if not case["picks"]["completed"]:
            blockers.append(name + "_no_completed_fills")
    return {
        "decision_coverage": decision_coverage(1, [gap] if gap else []),
        "benchmark_coverage": benchmark, "warnings": warnings, **scenarios,
        "diagnostic_status": "pending" if pending else "incomplete" if blockers else "diagnostic_only",
        "diagnostic_blockers": blockers,
    }


def evaluate(market: Market, snapshot: Path) -> dict:
    """Grade an original verified snapshot without modifying its records."""
    market = _snapshot_view(market)
    expected = _verified_snapshot(market, snapshot)
    settings = expected["settings"]
    cutoff = date.fromisoformat(expected["cutoff"])
    limit, horizon = settings["limit"], settings["horizon"]
    start = market.sessions.index(cutoff) + 1
    period = market.sessions[start:start + horizon]
    result = {**_summary(market, expected), "verified_forward": False, "verified_accuracy": False,
              "evidence_kind": "local_snapshot_replay"}
    if expected["format"] == 2:
        grade = evaluate_choices(market, expected["choices"])
        if isinstance(market, EvidenceMarket):
            from .forward_audit import session_audit
            result["session_audit"] = session_audit(market, expected)
        return {**result, **grade, **_economic_diagnostics(market, expected, period, grade)}
    if len(period) < horizon:
        return {**result, "status": "pending", "sessions_needed": horizon - len(period),
                "diagnostic_status": "pending", "diagnostic_blockers": ["pending_horizon"]}

    watch = [r for r in expected["candidates"] if r["status"] == "WATCH"]
    fee = _fee(settings["cost_bps"])
    outcomes = [_trade(market.series[r["ticker"]], period, r, fee) for r in watch]
    picks, pool = _Book(), _Book()
    picks.add(outcomes[:limit], limit)
    pool.add(outcomes, max(limit, len(watch)))
    return {
        **result, "status": "evaluated", "diagnostic_status": "diagnostic_only", "diagnostic_blockers": [],
        "first_session": period[0].isoformat(),
        "last_session": period[-1].isoformat(), "picks": picks.report(),
        "watch_pool": pool.report(), "vs_watch_pool": _matched(picks.windows, pool.windows),
        "selected_outcomes": [
            {"ticker": row["ticker"], "entry": trade.entry, "exit": trade.exit_price,
             "date": trade.day.isoformat(), "outcome": trade.reason,
             "net_return": trade.net, "net_pct": _pct(trade.net)}
            for row, trade in zip(watch[:limit], outcomes[:limit], strict=True)
        ],
    }
