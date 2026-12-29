"""Cross-check cumulative share counts for a single proposed paper position."""

from decimal import Decimal

from .entry_history import _instant, session_volume
from .evidence import _require

_SIDES = ("primary", "secondary")


class ProposalVolume:
    """Replay each feed's cumulative count for one listing in one session."""

    def __init__(self, proposal, history, session):
        self.ticker = proposal["ticker"]
        self.issuer = proposal["issuer"]
        self.requested = proposal["quantity"]
        self.stop = proposal["stop"]
        retired, disputed = history.retired_approvals(session) if history else ([], False)
        self.disputed = disputed and not history.unconfirmed
        self.active = bool(retired or disputed or history and history.has_approval_quote)
        volumes = [claim.volume for claim in retired if claim.volume is not None]
        if history:
            for event, volume in history.approvals:
                if (session.opening, "") <= event <= (session.close, ""):
                    _require(session.valid_at(event[0]), "Calendar unavailable at approval trade")
                    if volume is not None:
                        volumes.append(volume)
        self.floor = max(volumes, default=None)
        self.count = len(volumes)
        self.consumed = history.through if history is not None else None
        refused, self.unconfirmed = history.session_shortages(session) if history else ([], False)
        self.shortages = len(refused)
        self.shortage_floor = max((claim.volume for claim in refused), default=None)
        consumed = [claim.clocks["event_at"] for claim in retired]
        if refused:
            consumed.append(history.recovery)
            consumed.extend(t for claim in refused for t in claim.clocks.values())
        self.retry_through = max(consumed, default=None)
        self.minimum = max((n for n in (self.floor, self.shortage_floor) if n is not None), default=None)
        self.previous = {}
        self.pending = set()

    def split(self, snapshot):
        # Keep the original report intact for risk IDs and the common quote
        # validation independent of optional account evidence.
        plain = snapshot.copy()
        readings = {}
        for side in _SIDES:
            quotes = snapshot[side]["quotes"]
            _require(type(quotes) is list, "Expected a list of quotes")
            clean = []
            for quote in quotes:
                _require(type(quote) is dict, "Expected a quote record")
                if "session_volume" in quote:
                    _require(quote["ticker"] == self.ticker and quote["issuer"] == self.issuer
                             and side not in readings, "Session volume requires a unique proposal quote")
                    quote = quote.copy()
                    readings[side] = session_volume(quote.pop("session_volume"))
                    # An unknown offset would be lost in UTC normalization.
                    _instant(quote["event_at"])
                    _instant(quote["received_at"])
                    _instant(snapshot[side]["reported_at"])
                    _instant(snapshot["compared_at"])
                clean.append(quote)
            plain[side] = {**snapshot[side], "quotes": clean}
        return plain, readings

    def check(self, row, events, readings, diagnostics, reasons):
        if not (self.active or readings or self.pending or self.shortages or self.unconfirmed):
            return
        result = diagnostics["proposal_volume"] = {"floor": self.floor, "approvals": self.count}
        start = len(reasons)
        usable = row["status"] == "within_tolerance"
        stopped, recovered = [], []
        if self.shortages or self.unconfirmed:
            result.update(shortage_floor=self.shortage_floor, shortages=self.shortages)
        if self.unconfirmed:
            reasons.append(f"{self.ticker}/shortage_unconfirmed")
        if self.disputed:
            reasons.append(f"{self.ticker}/approval_unconfirmed")
        for side in _SIDES:
            # The paired price can be withheld even when one trade is valid.
            # Use the same independent clocks that prevent trade replay.
            event = events.get((self.ticker, side))
            current = result[side] = readings.get(side) if event is not None else None
            minimum = self.previous.get(side, self.minimum)
            if event is not None and self.retry_through and (event, "") <= self.retry_through:
                reasons.append(f"{self.ticker}/{side}_volume_stale")
                result[side] = None
                usable = False
                continue
            fresh = event is not None and (self.consumed is None or (event, "") > self.consumed)
            if not fresh:
                usable = False
            elif row["status"] == "within_tolerance" and Decimal(row[side]["price"]) <= self.stop:
                stopped.append(side)
            if current is not None and current < self.requested:
                issue = "shortfall"
            elif current is None and (self.minimum is not None or side in self.pending):
                issue = "missing"
            elif current is not None and minimum is not None and current < minimum:
                issue = "regressed"
            else:
                if fresh and current is not None:
                    self.previous[side] = current
                    recovered.append(side)
                continue
            if fresh and current is not None:
                self.pending.add(side)
            reasons.append(f"{self.ticker}/{side}_volume_{issue}")
        # A disputed or stopped quote can raise a feed's minimum, but it
        # cannot stand in for a fresh reading when the price becomes usable.
        if usable and not stopped:
            self.pending.difference_update(recovered)
        if len(reasons) > start:
            reasons.extend(f"{self.ticker}/{side}_stop_reached" for side in stopped)
