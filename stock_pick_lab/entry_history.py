"""Reconcile retained proposal evidence before a retrospective sizing check."""

from .calendar_receipts import PreciseReceipt, canonical, parse_receipt
from .data import _identity
from .evidence import _label, _require

_HEADER = {"proposal_id", "recovered_at", "last_consumed_at", "steps", "decisions"}
_COMMON = {"proposal_id", "id", "ticker", "issuer", "kind", "observed_at"}
_TERMINAL = ("rejection", "release", "cancellation", "expiry", "supersession", "fill")
_QUOTE_CLOCKS = ("event_at", "received_at", "replaced_at")


def _instant(text, cutoff=None):
    _require(type(text) is str and len(text) <= 64 and not text.endswith("-00:00"),
             "Expected a proposal time with known UTC offset")
    value = parse_receipt(text)
    instant = (value.floor, value.remainder) if isinstance(value, PreciseReceipt) else (value, "")
    _require(cutoff is None or instant <= (cutoff, ""), "Entry history must be available by the first comparison")
    return instant


def _records(rows, proposal, key, cutoff):
    """Each source may omit an event. Keep only records for the requested proposal."""
    records, seen = {}, set()
    for row in rows:
        _require(isinstance(row, dict) and _COMMON <= row.keys(), "Missing proposal evidence")
        kind = row["kind"]
        quote = kind == "quote_refusal"
        _require(row.keys() == _COMMON | (set(_QUOTE_CLOCKS) if quote else {"accepted"})
                 and (quote or kind in ("approval", *_TERMINAL) and type(row["accepted"]) is bool),
                 "Invalid entry decision or quote refusal")
        owner, event = _label(row["proposal_id"]), _label(row["id"])
        _require((owner, event) not in seen, "Repeated entry history ID")
        seen.add((owner, event))
        ticker = row["ticker"]
        _require(type(ticker) is str and ticker.count(":") == 1 and ":".join(_identity(*ticker.split(":"))) == ticker,
                 "Use an exchange-qualified proposal ticker")
        issuer = _label(row["issuer"])
        clocks = {"observed_at": _instant(row["observed_at"], cutoff)}
        if quote:
            # A rejected quote may itself have inconsistent clocks. Every
            # surviving stamp matters even if its evaluation was lost.
            clocks.update((k, _instant(row[k], cutoff)) for k in _QUOTE_CLOCKS if row[k] is not None)
        if owner == key:
            _require((ticker, issuer) == (proposal["ticker"], proposal["issuer"]),
                     "Entry history conflicts with the proposed listing")
            records[event] = kind, row.get("accepted"), clocks
    return records


class EntryHistory:
    """A proposal cannot be revived by a later approval or a replayed mark."""

    def __init__(self, proposal, cutoff):
        data = proposal["entry_history"]
        _require(type(data) is dict and data.keys() == _HEADER
                 and all(type(data[k]) is list for k in ("steps", "decisions"))
                 and len(data["steps"]) + len(data["decisions"]) <= 2000, "Invalid entry history")
        key = _label(data["proposal_id"])
        recovery = _instant(data["recovered_at"], cutoff)
        marker = data["last_consumed_at"]
        steps, decisions = (_records(data[k], proposal, key, cutoff) for k in ("steps", "decisions"))
        conflicts = 0
        common = steps.keys() & decisions.keys()
        for event in common:
            left, right = steps[event], decisions[event]
            if left[:2] != right[:2] or any(left[2][k] != right[2][k] for k in left[2].keys() & right[2].keys()):
                conflicts += 1
        self.counts = {"matched": len(common) - conflicts, "conflicts": conflicts,
                       "step_only": len(steps) - len(common), "decision_only": len(decisions) - len(common)}
        claims = (*steps.values(), *decisions.values())
        self.terminal = sorted({kind for kind, accepted, _ in claims if kind in _TERMINAL and accepted})
        self.through = None
        self.last = None
        if marker is not None or any(kind == "quote_refusal" for kind, _, _ in claims):
            times = [recovery]
            if marker is not None:
                times.append(_instant(marker, cutoff))
            times.extend(time for _, _, clocks in claims for time in clocks.values())
            self.through = max(times)
            floor, remainder = self.through
            self.last = canonical(PreciseReceipt(floor, remainder) if remainder else floor)

    def check(self, row):
        # Missing quotes and missing trade instants already block ordinary
        # sizing. A newer receipt alone cannot refresh an old trade.
        replayed = self.through is not None and any(
            mark and mark["event_at"] and _instant(mark["event_at"]) <= self.through
            for mark in (row["primary"], row["secondary"])
        )
        return {**self.counts, "terminal": self.terminal.copy(),
                "last_consumed_at": self.last, "replayed_quote": replayed}
