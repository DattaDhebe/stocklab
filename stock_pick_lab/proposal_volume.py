"""Cross-check cumulative share counts for a single proposed paper position."""

from .entry_history import _instant, session_volume
from .evidence import _require

_SIDES = ("primary", "secondary")


class ProposalVolume:
    """Only corroborated approval trades can establish a session minimum."""

    def __init__(self, proposal, history, session):
        self.ticker = proposal["ticker"]
        self.issuer = proposal["issuer"]
        self.requested = proposal["quantity"]
        self.active = history is not None and history.has_approval_quote
        volumes = []
        if self.active:
            for event, volume in history.approvals:
                if (session.opening, "") <= event <= (session.close, ""):
                    _require(session.valid_at(event[0]), "Calendar unavailable at approval trade")
                    if volume is not None:
                        volumes.append(volume)
        self.floor = max(volumes, default=None)
        self.count = len(volumes)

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

    def check(self, row, readings, diagnostics, reasons):
        if not self.active and not readings:
            return
        result = diagnostics["proposal_volume"] = {"floor": self.floor, "approvals": self.count}
        for side, other in (("primary", "secondary"), ("secondary", "primary")):
            # The price pair is withheld together. A reading remains usable
            # only if every quote issue belongs to the opposite report.
            valid = all(reason.startswith(other + "_") for reason in row["reasons"])
            current = result[side] = readings.get(side) if valid else None
            if current is not None and current < self.requested:
                issue = "shortfall"
            elif self.floor is not None and current is None:
                issue = "missing"
            elif self.floor is not None and current < self.floor:
                issue = "regressed"
            else:
                continue
            reasons.append(f"{self.ticker}/{side}_volume_{issue}")
