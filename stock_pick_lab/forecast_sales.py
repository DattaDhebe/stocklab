"""Reconcile simulated purchases with decisions recorded against the original rise calls."""

from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from .evidence import _clock, _label, _require
from .forecast_calendar import forecast_calendar
from .history import ForecastHistory
from .validation import _digest

_FIELDS = {"lot_id", "entry_id", "ticker", "issuer", "quantity", "signal_date", "reservation_id",
           "requested_at", "decided_at", "received_at", "expires_at", "accepted"}
_MAX_DELAY = timedelta(minutes=5)


def _check(decision, lot, opening, index, market, history):
    """A link establishes consistency within the supplied records, never authority."""
    buy = lot["entry"]
    ticker = lot["ticker"]
    if (index < 0 or set(decision) != _FIELDS or decision["lot_id"] != lot["id"]
            or decision["entry_id"] != buy["id"] or decision["ticker"] != ticker
            or decision["issuer"] != lot["issuer"] or type(decision["quantity"]) is not int
            or decision["quantity"] != buy["quantity"] or decision["signal_date"] != str(market.sessions[index])):
        return None, "decision_mismatch"
    if decision["accepted"] is not True:
        return None, "decision_rejected"
    if index not in history._records:
        return None, "missing_forecast"
    identifier, rows = history._records[index]
    if identifier != decision["reservation_id"]:
        return None, "reservation_mismatch"
    completed, calls = history._receipts[index]
    if ticker not in calls:
        return None, "not_called"
    row = rows[ticker]
    if row.issuer != lot["issuer"]:
        return None, "decision_mismatch"
    try:
        requested, decided, received, expires = (_clock(decision[k]) for k in
                                                 ("requested_at", "decided_at", "received_at", "expires_at"))
    except ValueError:
        return None, "decision_clock"
    if not (_clock(completed) <= requested <= decided <= received < opening
            and decided - requested <= _MAX_DELAY and _clock(buy["filled_at"]) < expires):
        return None, "decision_clock"
    return {"signal_date": decision["signal_date"], "reservation_id": identifier,
            "recorded_utc": completed, "decided_utc": decided.isoformat(),
            "rank": calls.index(ticker) + 1, "probability": row.probability,
            "profit_probability": row.profit_probability, "sale_rise_probability": row.sale_rise_probability}, None


def call_inventory(market, history):
    """Count scheduled signals whose entry sessions have elapsed at this cutoff."""
    _require(isinstance(history, ForecastHistory), "Supply the original forecast book and study ID")
    history._check(market, len(market.sessions) - 1)
    _require(history.forecast_calendar["calendar_digest"] == forecast_calendar(market)["calendar_digest"],
             "Forecast calendar differs from the loaded book")
    elapsed = [i for i in history._schedule if i + 1 < len(market.sessions)]
    records = [(str(market.sessions[i]), history._records[i][0] if i in history._records else None)
               for i in elapsed]
    return {
        "study_id": history.study_id, "model_id": history.model_id, "policy": "calls",
        "elapsed_signals": len(elapsed), "missing_signals": sum(r is None for _, r in records),
        "recorded_calls": sum(len(history._receipts[i][1]) for i in elapsed if i in history._receipts),
        "forecast_digest": _digest([history.study_id, records]),
    }


def match_decisions(market, history, source, lots):
    """Keep unseen receipts out of the inventory, duplicate detection and review identity."""
    inventory = call_inventory(market, history)
    _require(source["study_id"] == inventory["study_id"], "Sales belong to a different forecast study")
    evidence = market.evidence
    by_lot, by_entry = defaultdict(list), defaultdict(list)
    accepted = Counter()
    hashes = []
    for receipt in source["decisions"]:
        if _clock(receipt["received_at"]) > evidence.cutoff:
            continue
        by_lot[_label(receipt["lot_id"])].append(receipt)
        by_entry[_label(receipt["entry_id"])].append(receipt)
        if receipt.get("accepted") is True:
            accepted[receipt["reservation_id"], receipt["ticker"]] += 1
        hashes.append(_digest(receipt))
    indexes = {day: i for i, day in enumerate(market.sessions)}
    attempts = Counter((first, lot["ticker"]) for first, _, lot in lots)
    links = {}
    for first, _, lot in lots:
        code = lot["id"]
        one, two = by_lot[code], by_entry[lot["entry"]["id"]]
        if len(one) > 1 or len(two) > 1:
            links[code] = None, "ambiguous_decision"
        elif not one and not two:
            links[code] = None, "missing_decision"
        elif not one or not two or one[0] is not two[0]:
            links[code] = None, "decision_mismatch"
        elif attempts[first, lot["ticker"]] > 1:
            links[code] = None, "duplicate_call"
        else:
            opening = evidence._source.calendar[first].opening
            forecast, reason = _check(one[0], lot, opening, indexes[first] - 1, market, history)
            if forecast and accepted[forecast["reservation_id"], lot["ticker"]] > 1:
                forecast, reason = None, "duplicate_call"
            links[code] = forecast, reason
    calls = inventory["recorded_calls"]
    linked = sum(not reason for _, reason in links.values())
    _require(linked <= calls, "Duplicate forecast allocation")
    used = {(lot["id"], lot["entry"]["id"]) for _, _, lot in lots}
    report = {
        **inventory, "calls_without_lot": calls - linked,
        "linked_lots": linked, "disputed_lots": len(lots) - linked,
        "visible_receipts": len(hashes),
        "unmatched_receipts": sum((k, r["entry_id"]) not in used for k, entries in by_lot.items() for r in entries),
    }
    return links, report, sorted(hashes)


def write_linked_demo(output: Path, venue: str) -> dict:
    """Four fictional lots. Dispute two receipts while retaining the corresponding fills."""
    from .evidence import _day, load_evidence
    from .forecasts import _save, write_forecast_demo
    from .history import load_forecast_history

    demo = write_forecast_demo(output, venue, funded=True)
    evidence = load_evidence(Path(demo["evidence"]), _day(demo["as_of"]))
    market = evidence.market(selector=demo["selector"])
    history = load_forecast_history(market, Path(demo["book"]), demo["study_id"])
    calls = [(i, ticker) for i, (_, names) in history._receipts.items() for ticker in names]
    _require(evidence.synthetic and len(calls) >= 4, "Expected four fictional rise calls")
    lots, decisions = [], []
    for n, (i, ticker) in enumerate(calls[:4]):
        day = market.sessions[i + 1]
        session, bar = evidence._source.calendar[day], market.series[ticker][day]
        identifier, rows = history._records[i]
        shares, issuer = evidence.lots[ticker], rows[ticker].issuer
        start, end = session.opening.isoformat(), session.close.isoformat()
        entry = {"id": f"buy-{n}", "filled_at": start, "received_at": start,
                 "quantity": shares, "price": str(bar.open), "fee": "0.10"}
        sale = {**entry, "id": f"sell-{n}", "price": str(bar.close), "filled_at": end, "received_at": end}
        lots.append({"id": f"lot-{n}", "ticker": ticker, "issuer": issuer,
                     "entry": entry, "exit": sale if n < 3 else None})
        requested = _clock(history._receipts[i][0]) + timedelta(minutes=1)
        decided = (requested + timedelta(seconds=301 if n == 1 else 60)).isoformat()
        receipt = {"lot_id": f"lot-{n}", "entry_id": entry["id"], "ticker": ticker,
                   "issuer": issuer, "quantity": shares, "signal_date": str(market.sessions[i]),
                   "reservation_id": identifier, "requested_at": requested.isoformat(), "decided_at": decided,
                   "received_at": decided, "expires_at": end, "accepted": True}
        decisions.append(receipt)
        if n == 2:
            decisions.append({**receipt, "accepted": False})
    profile = evidence._source.profile
    book = {k: profile[k] for k in ("source_id", "exchange", "currency", "unit_scale", "calendar_id")}
    path = Path(output) / "demo.sales.json"
    _save(path, {**book, "format": 2, "kind": "paper_sales", "synthetic": True,
                 "study_id": history.study_id, "lots": lots, "decisions": decisions})
    return {**demo, "paper_sales": str(path)}
