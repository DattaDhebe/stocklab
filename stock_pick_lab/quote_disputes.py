"""Compare a selected listing's frozen daily price receipts at successive historical clocks."""

import re
from collections import defaultdict

from .evidence import Evidence, _clock, _day, _latest_price, _require
from .validation import _digest, _encode

_SELECTION = {"signal_date", "input_id", "admitted_at", "published_at"}
_SESSIONS = 253


def _window(ticker, issuer, days, claims):
    # Preserve every variant, including withdrawals, wrong issuers and superseded
    # revisions. Choosing the latest quote alone can hide a disputed earlier one.
    groups = defaultdict(list)
    receipts = []
    for (version, terms), received in claims.items():
        bar, owner, limits, withdrawn = terms
        groups[bar.date].append((received, version, terms))
        receipts.append([str(bar.date), owner, version, received.isoformat(), bar.open, bar.high,
                         bar.low, bar.close, bar.volume, limits, withdrawn])
    conflicts = revised = withdrawn = 0
    for records in groups.values():
        latest = _latest_price(records)
        if not latest or any(terms[1] != issuer for _, _, terms in records):
            conflicts += 1
        elif latest[1][3]:
            withdrawn += 1
        else:
            revised += latest[2] > 1
    identity = [ticker, issuer, str(days[0]), str(days[-1]), sorted(receipts, key=_encode)]
    return {"count": len(receipts), "digest": _digest(identity), "conflicts": conflicts,
            "withdrawn": withdrawn, "revised": revised, "missing": _SESSIONS - len(groups)}


class SelectionReview:
    """Reconstruct one earlier decision without replacing it with the latest evidence."""

    def __init__(self, market, compared):
        self.source, self.compared = market.evidence._source, compared
        self.sessions = market.sessions
        self.indices = {d: i for i, d in enumerate(self.sessions)}
        self.snapshots = {}
        self.prices, self.listings = defaultdict(list), defaultdict(list)
        for claim in self.source.observations:
            if claim[0] <= compared:
                self.prices[claim[2][0].key].append(claim)
        for ticker, owner, known, start, end, eligible, *_ in self.source.listings:
            self.listings[ticker].append((owner, known, start, end, eligible))

    def audit(self, row, selection):
        _require(isinstance(selection, dict) and selection.keys() == _SELECTION
                 and type(selection["input_id"]) is str and re.fullmatch("[0-9a-f]{64}", selection["input_id"]),
                 "Expected the original selection date, input ID and review clocks")
        day = _day(selection["signal_date"])
        _require(day in self.indices and day < self.sessions[-1], "Use an earlier scheduled selection date")
        i = self.indices[day]
        days = self.sessions[max(0, i + 1 - _SESSIONS):i + 1]
        decision = self.source.calendar[day].decision
        admission, publication = _clock(selection["admitted_at"]), _clock(selection["published_at"])
        _require(decision <= admission <= publication <= self.compared, "Invalid selection review chronology")
        if day not in self.snapshots:
            self.snapshots[day] = Evidence(self.source, day, None).input_id
        ticker, issuer = row["ticker"], row["issuer"]
        reasons = []
        if self.snapshots[day] != selection["input_id"]:
            reasons.append("snapshot_mismatch")
        owners = [(owner, start <= days[0] and day <= end and eligible)
                  for owner, known, start, end, eligible in self.listings[ticker]
                  if known <= decision and start <= day]
        if owners != [(issuer, True)]:
            reasons.append("selection_listing_unavailable")

        # A retransmission of exactly the same claim retains its first receipt.
        # Prices outside the original window never extend or shorten that window.
        claims, checks = {}, {}
        first_changed = state = None
        for stage, instant in (("decision", decision), ("admission", admission),
                               ("publication", publication), ("quote", self.compared)):
            changed = False
            for when, revision, terms in self.prices[ticker]:
                if when > instant or not days[0] <= terms[0].date <= day:
                    continue
                key = revision, terms
                if key not in claims or when < claims[key]:
                    claims[key] = when
                    changed = True
            if changed or state is None:
                state = _window(ticker, issuer, days, claims)
            checks[stage] = {"at": instant.isoformat(), **state}
            if first_changed is None and state["digest"] != checks["decision"]["digest"]:
                first_changed = stage
        if first_changed:
            reasons.append("price_window_changed")
        for field, reason in (("missing", "price_history_incomplete"), ("conflicts", "price_conflict"),
                              ("withdrawn", "price_withdrawn")):
            if any(check[field] for check in checks.values()):
                reasons.append(reason)
        if row["status"] != "within_tolerance" or not row["secondary"]["event_at"]:
            reasons.append("quote_unavailable")
        elif any(_clock(row[k]["event_at"]) < publication for k in ("primary", "secondary")):
            reasons.append("quote_before_publication")
        return {"kind": "direct" if day == self.sessions[-2] else "carried",
                "signal_date": str(day), "window_start": str(days[0]), "required_sessions": _SESSIONS,
                "input_id": selection["input_id"], "checks": checks, "first_changed": first_changed,
                "status": "withheld" if reasons else "unchanged", "reasons": reasons,
                "trading_authority": False}
