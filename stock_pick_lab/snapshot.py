"""Local, reproducible screen records. Checksums cannot establish capture time."""

import hashlib
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

from .replay import _Book, _matched, _pct, _trade
from .research import POLICY, Market

_NOTICE = ("Local timestamps and checksums cannot prove that a screen preceded its outcomes. "
           "This is a hypothetical replay, with no verified prediction accuracy.")


def _encode(value: object) -> bytes:
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _prefix(market: Market, cutoff: date) -> str:
    digest = hashlib.sha256()
    for key, series in sorted(market.series.items()):
        for day in sorted(d for d in series if d <= cutoff):
            b = series[day]
            prices = [float(x) for x in (b.open, b.high, b.low, b.close)]
            digest.update(_encode([key, day.isoformat(), *prices, b.volume]) + b"\n")
    return digest.hexdigest()


def _record(market: Market, cutoff: date, stamp: str, limit: int, horizon: int,
            cost_bps: float) -> dict:
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer from 1 to 50")
    if type(horizon) is not int or not 1 <= horizon <= 252:
        raise ValueError("horizon must be an integer from 1 to 252")
    if type(cost_bps) not in (int, float) or not 0 <= cost_bps <= 1000:
        raise ValueError("cost_bps must be a number from 0 to 1000")
    if cutoff not in market.sessions:
        raise ValueError("The saved cutoff must be an observed exchange session in this dataset")
    rows = market.candidates(market.sessions.index(cutoff))
    watch = [r["ticker"] for r in rows if r["status"] == "WATCH"]
    record = {
        "format": 1, "policy": POLICY, "cutoff": cutoff.isoformat(), "captured_utc": stamp,
        "settings": {"exchange": market.exchange, "benchmark": market.benchmark,
                     "min_turnover": float(market.min_turnover), "limit": limit,
                     "horizon": horizon, "cost_bps": float(cost_bps)},
        "input_sha256": _prefix(market, cutoff), "selected": watch[:limit],
        "watch_count": len(watch), "excluded_count": len(rows) - len(watch),
        "candidates": rows, "notice": _NOTICE,
    }
    record["record_sha256"] = hashlib.sha256(_encode(record)).hexdigest()
    return record


def _summary(market: Market, record: dict) -> dict:
    return {"context": market.context(),
            **{k: v for k, v in record.items() if k != "candidates"}}


def capture(market: Market, output: Path, limit: int = 3, horizon: int = 5,
            cost_bps: float = 20.0) -> dict:
    """Write a new private file. Never overwrite a previous screen."""
    record = _record(market, market.as_of, datetime.now(UTC).isoformat(), limit, horizon, cost_bps)
    text = json.dumps(record, indent=2, allow_nan=False) + "\n"
    with open(output, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as file:
        file.write(text)
    return {"status": "captured", "output": str(output), **_summary(market, record)}


def _unique(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate snapshot field")
    return obj


def evaluate(market: Market, snapshot: Path) -> dict:
    """Reconstruct the original cross section before looking at any later outcomes."""
    try:
        saved = json.loads(Path(snapshot).read_text(encoding="utf-8"), object_pairs_hook=_unique)
        settings = saved["settings"]
        cutoff = date.fromisoformat(saved["cutoff"])
        stamp = saved["captured_utc"]
        if datetime.fromisoformat(stamp).tzinfo != UTC:
            raise ValueError("Expected a UTC timestamp")
        expected = _record(market, cutoff, stamp, settings["limit"], settings["horizon"],
                           settings["cost_bps"])
        matches = _encode(expected) == _encode(saved)
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid snapshot or missing cutoff: {exc}") from None
    if not matches:
        raise ValueError("Snapshot, input history, policy or settings changed. Use the original inputs.")

    limit, horizon = settings["limit"], settings["horizon"]
    start = market.sessions.index(cutoff) + 1
    period = market.sessions[start:start + horizon]
    result = _summary(market, expected)
    if len(period) < horizon:
        return {**result, "status": "pending", "sessions_needed": horizon - len(period)}

    watch = [r for r in expected["candidates"] if r["status"] == "WATCH"]
    fee = settings["cost_bps"] / 10_000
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
             "date": trade.day.isoformat(), "outcome": trade.reason, "net_pct": _pct(trade.net)}
            for row, trade in zip(watch[:limit], outcomes[:limit], strict=True)
        ],
    }
