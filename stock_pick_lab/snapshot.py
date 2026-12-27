"""Local, reproducible screen records. Checksums cannot establish capture time."""

import hashlib
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

from .arithmetic import checked_float
from .economics import capture_choices, evaluate_choices
from .evidence import _record_clock
from .provenance import ReplayVersionError, implementation_pin, require_implementation
from .replay import _Book, _fee, _matched, _pct, _trade
from .research import Market

_NOTICE = ("Local timestamps and checksums cannot prove that a screen preceded its outcomes. "
           "This is a hypothetical replay, with no verified prediction accuracy.")


def _encode(value: object) -> bytes:
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _record(market: Market, cutoff: date, stamp: str, limit: int, horizon: int,
            cost_bps: float | None, *, economic=False, capital=100000.0) -> dict:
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
    rows = market.candidates(market.sessions.index(cutoff))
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
        record["choices"] = capture_choices(market, limit, cost_bps, capital,
                                            index=market.sessions.index(cutoff))
        record["settings"].update(capital=capital, cost_bps=record["choices"]["cost_bps"])
    else:
        record["settings"]["cost_bps"] = float(cost_bps)
    record["record_sha256"] = hashlib.sha256(_encode(record)).hexdigest()
    return record


def _summary(market: Market, record: dict) -> dict:
    return {"context": market.context(),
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


def capture(market: Market, output: Path, limit: int = 3, horizon: int = 5,
            cost_bps: float | None = None, *, economic=False, capital=100000.0) -> dict:
    """Write a new private file. Never overwrite a previous screen."""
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
        if market.evidence.cutoff > now:
            raise ValueError("Evaluation clock precedes the valuation cutoff")
    elif market.as_of > now.date():
        raise ValueError("Evaluation clock precedes the CSV valuation date in UTC")
    try:
        saved = json.loads(Path(snapshot).read_text(encoding="utf-8"), object_pairs_hook=_unique,
                           parse_float=checked_float)
        if saved["format"] == 2:
            _check_economic_record(saved)
        settings = saved["settings"]
        cutoff = date.fromisoformat(saved["cutoff"])
        stamp = saved["captured_utc"]
        captured = _record_clock(stamp)
        if captured > now:
            raise ValueError("Evaluation clock precedes capture")
        _check_capture_clock(market, cutoff, captured)
        expected = _record(market, cutoff, stamp, settings["limit"], settings["horizon"],
                           settings["cost_bps"], economic=saved["format"] == 2,
                           capital=settings.get("capital", 100000.0))
        matches = _encode(expected) == _encode(saved)
    except ReplayVersionError:
        raise
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError, AttributeError) as exc:
        raise ValueError(f"Invalid snapshot or missing cutoff: {exc}") from None
    if not matches:
        raise ValueError("Snapshot, input history, policy or settings changed. Use the original inputs.")
    return expected


def evaluate(market: Market, snapshot: Path) -> dict:
    """Grade an original verified snapshot without modifying its records."""
    expected = _verified_snapshot(market, snapshot)
    settings = expected["settings"]
    cutoff = date.fromisoformat(expected["cutoff"])
    limit, horizon = settings["limit"], settings["horizon"]
    start = market.sessions.index(cutoff) + 1
    period = market.sessions[start:start + horizon]
    result = {**_summary(market, expected), "verified_forward": False,
              "evidence_kind": "local_snapshot_replay"}
    if expected["format"] == 2:
        return {**result, **evaluate_choices(market, expected["choices"])}
    if len(period) < horizon:
        return {**result, "status": "pending", "sessions_needed": horizon - len(period)}

    watch = [r for r in expected["candidates"] if r["status"] == "WATCH"]
    fee = _fee(settings["cost_bps"])
    outcomes = [_trade(market.series[r["ticker"]], period, r, fee) for r in watch]
    picks, pool = _Book(), _Book()
    picks.add(outcomes[:limit], limit)
    pool.add(outcomes, max(limit, len(watch)))
    return {
        **result, "status": "evaluated", "first_session": period[0].isoformat(),
        "last_session": period[-1].isoformat(), "picks": picks.report(),
        "watch_pool": pool.report(), "vs_watch_pool": _matched(picks.windows, pool.windows),
        "selected_outcomes": [
            {"ticker": row["ticker"], "entry": trade.entry, "exit": trade.exit_price,
             "date": trade.day.isoformat(), "outcome": trade.reason,
             "net_return": trade.net, "net_pct": _pct(trade.net)}
            for row, trade in zip(watch[:limit], outcomes[:limit], strict=True)
        ],
    }
