"""Audit complete observation windows independently of any simulated exit."""

from bisect import bisect_left
from datetime import date

from .data import _valid_volume
from .economics import _bar_at, _mature_sessions
from .evidence import Evidence, EvidenceMarket, _require

_HORIZONS = (15, 90)


def window_views(
    market: EvidenceMarket, signal_index: int, horizon: int,
) -> tuple[tuple[date, ...], EvidenceMarket, EvidenceMarket]:
    """Return scheduled sessions, the terminal decision vintage and the latest claims."""
    _require(isinstance(market, EvidenceMarket), "Supply dated evidence")
    _require(type(horizon) is int and horizon in _HORIZONS, "Expected a 15- or 90-session horizon")
    _require(type(signal_index) is int and 0 <= signal_index < len(market.sessions), "Invalid signal index")
    end = signal_index + horizon
    days = _mature_sessions(market)
    _require(end < len(days), "Observation window is pending")
    period = days[signal_index + 1:end + 1]
    # at() on the final session can include a custom cutoff later than the
    # scheduled decision. Keep those corrections in the latest view only.
    original = Evidence(market.evidence._source, period[-1], None)
    return (period, original.market(market.min_turnover, selector=market.selector),
            market._outcome_market(period[-1]))


def _gap(day, reason):
    return {"complete": False, "first_gap": day.isoformat(), "reason": reason}


def coverage(view: EvidenceMarket, row: dict, signal: date, period: tuple[date, ...]) -> dict:
    """Check a frozen issuer from the first session after the signal through the horizon.

    Observed prices include zero-volume sessions. Neither fills nor dividend
    payments are inferred here. An exit does not shorten this observation clock.
    """
    _require(isinstance(view, EvidenceMarket) and type(signal) is date
             and isinstance(period, tuple) and len(period) in _HORIZONS, "Invalid observation window")
    days = _mature_sessions(view)
    start = bisect_left(days, signal)
    _require(start < len(days) and days[start] == signal
             and days[start + 1:start + 1 + len(period)] == period, "Expected consecutive sessions after signal")
    evidence, ticker = view.evidence, row["ticker"]
    reasons = evidence.blocked.get(ticker, ())
    if "ambiguous_listing" in reasons:
        return _gap(period[0], "ambiguous_listing")
    if ticker not in evidence.issuers or evidence.issuers[ticker] != row["issuer"]:
        return _gap(period[0], "issuer_changed")
    # A delisting after the window can also set listing_ineligible at the
    # current cutoff. Test the dated interval separately from eligibility.
    if evidence.first[ticker] > signal or ("listing_ineligible" in reasons and any(
            key == ticker and not eligible for key, _, _, _, _, eligible, *_ in evidence._listings)):
        return _gap(period[0], "listing_ineligible")

    bars = view.series.get(ticker, {})
    actions = {a["ex_date"]: a for a in evidence.actions.get(ticker, ()) if signal < a["ex_date"] <= period[-1]}
    # Apply the actions_between guards session by session so the first
    # failure is dated without repeatedly scanning the entire calendar.
    previous = signal
    for day in period:
        if day > evidence._end[ticker]:
            return _gap(day, "listing_ineligible")
        if not evidence.calendar_allows_fill(day):
            return _gap(day, "calendar_unavailable")
        if day not in evidence._inventory or (ticker, day) in evidence._unresolved_actions:
            return _gap(day, "actions_unknown")
        action = actions.get(day)
        if action:
            if not action.get("known_before_open"):
                return _gap(day, "action_timing")
            if action["kind"] == "dividend":
                # Mirror Evidence._adjust without relying on a listing-wide
                # blocker that might concern an ex-date after this window.
                prior = _bar_at(bars, ticker, previous)
                if prior is None or not _valid_volume(prior.volume) or action["amount"] >= prior.close:
                    return _gap(day, "actions_unknown")
            elif action["kind"] != "split":
                return _gap(day, "unsupported_action")
        bar = _bar_at(bars, ticker, day)
        if bar is None:
            return _gap(day, "missing_session")
        if not _valid_volume(bar.volume):
            return _gap(day, "invalid_volume")
        previous = day
    return {"complete": True, "first_gap": None, "reason": None}
