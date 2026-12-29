"""Reconcile retained proposal evidence before a retrospective sizing check."""

from dataclasses import dataclass

from .calendar_receipts import PreciseReceipt, canonical, parse_receipt
from .data import _identity
from .evidence import _label, _require

_HEADER = {"proposal_id", "recovered_at", "last_consumed_at", "steps", "decisions"}
_COMMON = {"proposal_id", "id", "ticker", "issuer", "kind", "observed_at"}
_TERMINAL = ("rejection", "release", "cancellation", "expiry", "supersession", "fill")
_QUOTE_CLOCKS = ("event_at", "received_at", "replaced_at")
_REPLACEMENT_CLOCKS = ("replacement_event_at", "replacement_received_at")


@dataclass(frozen=True)
class _Decision:
    kind: str
    accepted: bool | None
    clocks: dict
    automatic: bool
    volume: int | None
    malformed: int = 0
    required_shares: int | None = None

    def conflicts(self, other):
        return (self.kind != other.kind or self.accepted != other.accepted
                or self.automatic != other.automatic or self.volume != other.volume
                or self.required_shares != other.required_shares
                or any(self.clocks[k] != other.clocks[k] for k in self.clocks.keys() & other.clocks.keys()))


def session_volume(value):
    _require(value is None or type(value) is int and 0 <= value <= 10**15,
             "Use a whole session volume in shares or null")
    return value


def _available(instant, cutoff):
    _require(cutoff is None or instant <= (cutoff, ""), "Entry history must be available by the first comparison")
    return instant


def _instant(text, cutoff=None):
    _require(type(text) is str and len(text) <= 64 and not text.endswith("-00:00"),
             "Expected a proposal time with known UTC offset")
    value = parse_receipt(text)
    instant = (value.floor, value.remainder) if isinstance(value, PreciseReceipt) else (value, "")
    return _available(instant, cutoff)


def _refusal_clocks(row, cutoff, recover):
    """Read each retained time independently. A valid future time always invalidates the input."""
    clocks, malformed = {}, 0
    for field in ("observed_at", *_QUOTE_CLOCKS, *_REPLACEMENT_CLOCKS):
        text = row.get(field)
        if field != "observed_at" and text is None:
            continue
        try:
            instant = _instant(text)
        except ValueError:
            if not recover:
                raise
            malformed += 1
        else:
            clocks[field] = _available(instant, cutoff)
    return clocks, malformed


def _records(rows, proposal, key, cutoff, sizing, *, recover_refusals=False, shortages=None, prior=None):
    """Preserve proposal ownership separately from listing-wide volume evidence."""
    records, seen = {}, set()
    for row in rows:
        _require(isinstance(row, dict) and _COMMON <= row.keys(), "Missing proposal evidence")
        kind = row["kind"]
        quote = kind == "quote_refusal"
        automatic = "approval_quote" in row
        fields = _COMMON | (set(_QUOTE_CLOCKS) if quote else {"accepted"})
        if quote and recover_refusals and "replacement_event_at" in row:
            fields.update(_REPLACEMENT_CLOCKS)
        limited = sizing and quote and "shortage" in row
        if limited:
            fields.add("shortage")
        if automatic:
            _require(sizing and kind == "approval" and row.get("accepted") is True,
                     "Only an accepted sizing approval can supply a quote")
            fields.add("approval_quote")
        _require(row.keys() == fields
                 and (quote or kind in ("approval", *_TERMINAL) and type(row["accepted"]) is bool),
                 "Invalid entry decision or quote refusal")
        owner, event = _label(row["proposal_id"]), _label(row["id"])
        _require((owner, event) not in seen, "Repeated entry history ID")
        seen.add((owner, event))
        ticker = row["ticker"]
        _require(type(ticker) is str and ticker.count(":") == 1 and ":".join(_identity(*ticker.split(":"))) == ticker,
                 "Use an exchange-qualified proposal ticker")
        issuer = _label(row["issuer"])
        if quote:
            clocks, malformed = _refusal_clocks(row, cutoff, recover_refusals and not limited)
        else:
            clocks, malformed = {"observed_at": _instant(row["observed_at"], cutoff)}, 0
        volume = required = None
        if limited:
            saved = row["shortage"]
            _require(type(saved) is dict and saved.keys() == {"session_volume", "required_shares"}
                     and {"event_at", "received_at"} <= clocks.keys()
                     and clocks["event_at"] <= clocks["received_at"] <= clocks["observed_at"],
                     "Incomplete volume refusal or unavailable quote")
            volume = session_volume(saved["session_volume"])
            required = session_volume(saved["required_shares"])
            _require(volume is not None and required is not None and volume < required,
                     "A volume refusal requires fewer reported shares than needed")
        if automatic:
            saved = row["approval_quote"]
            _require(type(saved) is dict and saved.keys() == {"event_at", "received_at", "session_volume"},
                     "Incomplete approval quote")
            volume = session_volume(saved["session_volume"])
            clocks.update((k, _instant(saved[k], cutoff)) for k in ("event_at", "received_at"))
            _require(clocks["event_at"] <= clocks["received_at"] <= clocks["observed_at"],
                     "Approval quote unavailable at the decision")
        same_listing = (ticker, issuer) == (proposal["ticker"], proposal["issuer"])
        claim = _Decision(kind, row.get("accepted"), clocks, automatic, volume, malformed, required)
        if owner == key:
            _require(same_listing, "Entry history conflicts with the proposed listing")
            records[event] = claim
        elif same_listing and prior is not None:
            prior[owner, event] = claim
        if limited and same_listing and shortages is not None:
            shortages[owner, event] = claim
    return records


def _retired_grants(steps, decisions):
    """A closed, unfilled request can establish volume, never authority for its replacement."""
    closed, grants = {}, []
    for key in steps.keys() | decisions.keys():
        left, right = steps.get(key), decisions.get(key)
        owner, _ = key
        for claim in (left,) if left == right else (left, right):
            if claim is None:
                continue
            if claim.automatic:
                grants.append((owner, claim, left != right))
            elif claim.accepted and claim.kind in _TERMINAL and claim.kind != "fill":
                closure = (claim.clocks["observed_at"], left != right)
                if owner not in closed or closure < closed[owner]:
                    closed[owner] = closure
    for owner, claim, unmatched in grants:
        if owner in closed:
            end, disputed = closed[owner]
            yield end, claim, disputed or unmatched or claim.clocks["observed_at"] > end


class EntryHistory:
    """A proposal cannot be revived by a later approval or a replayed mark."""

    def __init__(self, proposal, cutoff, *, sizing=False, recover_refusals=False):
        data = proposal["entry_history"]
        _require(type(data) is dict and data.keys() == _HEADER
                 and all(type(data[k]) is list for k in ("steps", "decisions"))
                 and len(data["steps"]) + len(data["decisions"]) <= 2000, "Invalid entry history")
        key = _label(data["proposal_id"])
        self.recovery = _instant(data["recovered_at"], cutoff)
        marker = data["last_consumed_at"]
        refusals = {"steps": {}, "decisions": {}}
        prior = {"steps": {}, "decisions": {}}
        steps, decisions = (_records(data[k], proposal, key, cutoff, sizing, recover_refusals=recover_refusals,
                                     shortages=refusals[k], prior=prior[k]) for k in refusals)
        self.retired = list(_retired_grants(**prior))
        self.shortages = [(refusals["steps"].get(k), refusals["decisions"].get(k))
                          for k in refusals["steps"].keys() | refusals["decisions"].keys()]
        self._records = {"steps": steps, "decisions": decisions}
        conflicts = 0
        self.approvals = []
        self.grants = {}
        common = steps.keys() & decisions.keys()
        for event in common:
            left, right = steps[event], decisions[event]
            if left.conflicts(right):
                conflicts += 1
            elif left.kind == "approval" and left.accepted:
                self.grants[event] = left
                if left.automatic:
                    self.approvals.append((left.clocks["event_at"], left.volume))
        self.counts = {"matched": len(common) - conflicts, "conflicts": conflicts,
                       "step_only": len(steps) - len(common), "decision_only": len(decisions) - len(common)}
        claims = (*steps.values(), *decisions.values())
        self.terminal = sorted({r.kind for r in claims if r.kind in _TERMINAL and r.accepted})
        self.unconfirmed = any((steps.get(k) or decisions[k]).automatic for k in steps.keys() ^ decisions.keys())
        events = [r.clocks["event_at"] for r in claims if r.automatic]
        self.has_approval_quote = bool(events)
        if malformed := sum(r.malformed for r in claims):
            # Recovery can restrict a sizing check. It cannot supply evidence for a purchase.
            self.counts["malformed_clocks"] = malformed
            events.append((cutoff, ""))
        self.through = None
        self.last = None
        if marker is not None or any(r.kind == "quote_refusal" for r in claims):
            events.append(self.recovery)
            if marker is not None:
                events.append(_instant(marker, cutoff))
            events.extend(time for r in claims for time in r.clocks.values())
        if events:
            self.through = max(events)
            floor, remainder = self.through
            self.last = canonical(PreciseReceipt(floor, remainder) if remainder else floor)

    def session_shortages(self, session, *, as_of=None):
        """Match original refusal IDs before including evidence in a later proposal."""
        matched, unconfirmed = [], False
        for step, decision in self.shortages:
            for claim in (step, decision):
                if claim is None or as_of is not None and claim.clocks["observed_at"] > as_of:
                    continue
                event = claim.clocks["event_at"]
                if (session.opening, "") <= event <= (session.close, ""):
                    _require(session.valid_at(event[0]), "Calendar unavailable at refused trade")
                    if step != decision:
                        unconfirmed = True
                    else:
                        matched.append(claim)
                    break
        return matched, unconfirmed

    def retired_approvals(self, session, *, as_of=None):
        """Match both records and use only retirements visible at this decision."""
        matched, unconfirmed = [], False
        for end, claim, disputed in self.retired:
            if as_of is not None and max(end, claim.clocks["observed_at"]) > as_of:
                continue
            event = claim.clocks["event_at"]
            if (session.opening, "") <= event <= (session.close, ""):
                _require(session.valid_at(event[0]), "Calendar unavailable at approval trade")
                if disputed:
                    unconfirmed = True
                else:
                    matched.append(claim)
        return matched, unconfirmed

    def purchase_conflict(self, proposal, bought, copies):
        """Other visible receipts can contradict a purchase, never supply its approval."""
        if self.terminal:
            return "proposal_closed"
        owner = proposal["entry_history"]["proposal_id"]
        mismatch = False
        for source, event in copies:
            try:
                if _instant(event["observed_at"]) > (bought, ""):
                    continue
                claim = _records([event], proposal, owner, bought, True)[event["id"]]
                if claim.kind in _TERMINAL and claim.accepted:
                    return "proposal_closed"
                original = self._records[source].get(event["id"])
                # A failed attempt with a distinct ID does not change the proposal.
                if original is None and claim.accepted is False:
                    continue
                if claim != original:
                    mismatch = True
            except (ValueError, KeyError, TypeError, OverflowError):
                mismatch = True
        return "decision_mismatch" if mismatch else None

    def check(self, row):
        # Missing quotes and missing trade instants already block ordinary
        # sizing. A newer receipt alone cannot refresh an old trade.
        replayed = self.through is not None and any(
            mark and mark["event_at"] and _instant(mark["event_at"]) <= self.through
            for mark in (row["primary"], row["secondary"])
        )
        return {**self.counts, "terminal": self.terminal.copy(),
                "last_consumed_at": self.last, "replayed_quote": replayed}
