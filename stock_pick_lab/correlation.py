"""Aligned daily observations for existing exposures and paper proposals."""

from datetime import date
from fractions import Fraction
from itertools import pairwise
from math import inf, isfinite, sqrt


def aligned_closes(series, days, ticker):
    """Accept the whole scheduled window or none of it, including adjusted volume."""
    if any(type(day) is not date for day in days) or any(a >= b for a, b in pairwise(days)):
        return None
    prices = []
    for day in days:
        bar = series.get(day)
        if (type(getattr(bar, "date", None)) is not date or bar.date != day
                or getattr(bar, "key", None) != ticker):
            return None
        values = (getattr(bar, field, None) for field in ("open", "high", "low", "close", "volume"))
        if any(type(v) not in (int, float) or not 0 < v < inf for v in values):
            return None
        if not (bar.low < bar.high and bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high):
            return None
        prices.append(bar.close)
    return tuple(prices)


def simple_returns(prices):
    if prices is None:
        return None
    try:
        moves = tuple(b / a - 1 for a, b in pairwise(prices))
    except ArithmeticError:
        return None
    return moves if all(isfinite(r) and r > -1 for r in moves) else None


def _centered(prices):
    if simple_returns(prices) is None:
        return None
    # Use the decimal text of the adjusted closes for the exact boundary.
    # Twenty times the centered return removes the need for a rounded mean.
    moves = [b / a - 1 for a, b in pairwise(Fraction(str(p)) for p in prices)]
    total = sum(moves)
    return tuple(len(moves) * r - total for r in moves)


def _compare(left, right, limit):
    product = sum(x * y for x, y in zip(left, right, strict=True))
    variance = sum(x * x for x in left) * sum(y * y for y in right)
    if not variance:
        return None, "unknown", "zero_variance"
    squared = product ** 2 / variance
    blocked = squared * 10000 ** 2 >= limit ** 2
    # Only the display uses a floating-point square root. A rounded value
    # at the limit must never change the decision.
    coefficient = sqrt(squared) * (-1 if product < 0 else 1)
    return (coefficient, "limit", "absolute_limit") if blocked else (coefficient, "clear", None)


def _changes(prior, first, listings):
    """First new version for each name after the frozen decision, excluding exact repeats."""
    source = prior._source
    changed = {}

    def record(ticker, when):
        if ticker in listings and prior.cutoff < when:
            changed[ticker] = min(when, changed.get(ticker, when))

    seen = {(version, terms) for when, version, terms in prior._observations
            if first <= terms[0].date <= prior.as_of and terms[0].key in listings}
    for when, version, terms in source.observations:
        bar = terms[0]
        if prior.cutoff < when and first <= bar.date <= prior.as_of and (version, terms) not in seen:
            record(bar.key, when)
    for ticker, _, action in source.actions:
        if first <= action["ex_date"] <= prior.as_of:
            record(ticker, action["known_at"])
    for ticker, _, when, start, *_ in source.listings:
        if start <= prior.as_of:
            record(ticker, when)
    return changed


def _history(prior, days, ticker, issuer, bars):
    if len(days) < 21:
        return None, "short_history"
    if (prior.issuers.get(ticker) != issuer
            or {"ambiguous_listing", "listing_ineligible"} & set(prior.blocked.get(ticker, ()))):
        return None, "listing_unavailable"
    for day in days:
        if not prior._source.calendar[day].valid_at(prior._source.calendar[day].decision):
            return None, "calendar_unavailable"
        if (day not in prior._inventory or (ticker, day) in prior._unresolved_actions
                or (day != days[0] and (ticker, day) in prior._unadjusted_dividends)):
            return None, "actions_unavailable"
    values = _centered(aligned_closes(bars, days, ticker))
    return (values, None) if values else (None, "history_unavailable")


class ProposalCorrelation:
    """Compare every current holding to a new proposal using only the prior close."""

    def __init__(self, market, holdings, proposal):
        self.ticker = proposal["ticker"]
        self.limit = proposal["max_abs_correlation_bps"]
        requested = {**holdings, self.ticker: proposal["issuer"]}
        index = len(market.sessions) - 2
        prior = market.at(index) if index >= 0 else None
        days = prior.sessions[-21:] if prior else ()
        series = market.signal_series(index) if prior else {}
        self.reference = {
            "policy": "paper-absolute-correlation-v1", "max_abs_correlation_bps": self.limit,
            "first_session": str(days[0]) if len(days) == 21 else None,
            "last_session": str(days[-1]) if days else None,
            "reference_id": prior.input_id if prior else None,
        }
        self.changed = _changes(prior, days[0], requested) if prior else {}
        self.pairs = []
        proposed, issue = _history(prior, days, self.ticker, proposal["issuer"], series.get(self.ticker, {}))
        for ticker, issuer in holdings.items():
            held, problem = _history(prior, days, ticker, issuer, series.get(ticker, {}))
            if issue or problem:
                value, status = None, "unknown"
                reason = "proposal_" + issue if issue else "holding_" + problem
            else:
                value, status, reason = _compare(proposed, held, self.limit)
            self.pairs.append({"ticker": ticker, "issuer": issuer, "observations": 20 if value is not None else 0,
                               "coefficient": value, "status": status, "reason": reason})

    def review(self, compared, reasons):
        pairs = []
        for row in self.pairs:
            ticker = row["ticker"]
            pair = row.copy()
            for name, side in ((self.ticker, "proposal"), (ticker, "holding")):
                if name in self.changed and self.changed[name] <= compared:
                    pair.update(status="unknown", coefficient=None, observations=0, reason=side + "_reference_changed")
                    break
            if pair["status"] != "clear":
                reasons.append(f"{ticker}/correlation_{pair['status']}")
            pairs.append(pair)
        outcomes = {pair["status"] for pair in pairs}
        status = "limit" if "limit" in outcomes else "unknown" if "unknown" in outcomes else "clear"
        return {**self.reference, "pairs": pairs, "status": status}
