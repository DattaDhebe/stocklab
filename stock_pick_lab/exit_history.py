"""Check retained refusal evidence for one paper position without reconstructing a sale."""

from .calendar_receipts import PreciseReceipt, canonical, parse_receipt
from .evidence import _label, _require

_HEADER = {"lot_id", "proposal_id", "opened_at", "steps", "decisions"}
_STEP = {"id", "lot_id", "proposal_id", "opened_at", "ticker", "issuer", "trigger", "reason",
         "event_at", "received_at", "decided_at"}


def _time(text):
    _require(type(text) is str and len(text) <= 64 and not text.endswith("-00:00"),
             "Expected a refusal instant with a known offset")
    value = parse_receipt(text)
    return (value.floor, value.remainder) if isinstance(value, PreciseReceipt) else (value, "")


def _records(rows, lot, opened, cutoff, *, decisions):
    fields = _STEP | {"status"} if decisions else _STEP
    claims = {}
    previous = opened
    for row in rows:
        _require(isinstance(row, dict) and row.keys() == fields
                 and (not decisions or row["status"] == "refused")
                 and row["trigger"] in ("stop", "target") and row["reason"] in ("price_limit", "volume"),
                 "Expected a retained protective refusal")
        key = _label(row["id"])
        _require(key not in claims, "Duplicate refusal ID")
        _require(all(row[k] == value for k, value in lot.items()) and _time(row["opened_at"]) == opened,
                 "Protective refusal differs from the opening lot")
        event, received = _time(row["event_at"]), _time(row["received_at"])
        decided = None
        if decisions or row["reason"] == "price_limit" or row["decided_at"] is not None:
            decided = _time(row["decided_at"])
        _require(previous < event <= received <= (decided or received) <= cutoff,
                 "Invalid or replayed protective refusal clock")
        previous = decided or received
        claims[key] = (event, received, decided, row["trigger"], row["reason"])
    return claims


def audit_exit_history(data, row, pending, session, compared):
    """Bind steps to completed refusals. Even unmatched clocks consume their quotes."""
    _require(isinstance(data, dict) and data.keys() == _HEADER
             and all(type(data[k]) is list for k in ("steps", "decisions"))
             and 1 <= len(data["steps"]) + len(data["decisions"]) <= 2000, "Invalid protective exit history")
    lot = {"lot_id": _label(data["lot_id"]), "proposal_id": _label(data["proposal_id"]),
           "ticker": row["ticker"], "issuer": row["issuer"]}
    opened = _time(data["opened_at"])
    steps = _records(data["steps"], lot, opened, (compared, ""), decisions=False)
    decisions = _records(data["decisions"], lot, opened, (compared, ""), decisions=True)
    matches = sum(claim == decisions.get(key) for key, claim in steps.items())
    records = (*steps.values(), *decisions.values())
    watermark = max(decided or received for _, received, decided, _, _ in records)
    floor, fraction = watermark
    last = PreciseReceipt(floor, fraction) if fraction else floor
    replayed = any(row[k] and row[k]["event_at"] and _time(row[k]["event_at"]) <= watermark
                   for k in ("primary", "secondary"))
    volume = any(reason == "volume" and (session.opening, "") <= event <= (session.close, "")
                 for event, _, _, _, reason in records)
    return {
        "unmatched_steps": len(steps) - matches, "unmatched_decisions": len(decisions) - matches,
        "matched": matches, "last_consumed_at": canonical(last), "replayed_quote": replayed,
        "same_session_volume_required": volume,
        "pending_supported": (matches == len(steps) == len(decisions)
                              and all(record[3] == pending for record in records)),
    }
