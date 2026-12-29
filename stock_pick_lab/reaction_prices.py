"""Observe local announcement responses on the original session decision clocks."""

from bisect import bisect_left
from datetime import date
from fractions import Fraction
from itertools import pairwise
from statistics import median

from .data import _identity
from .economics import _mature_sessions, _raw_quote
from .evidence import EvidenceMarket, _label, _require

_HORIZONS = (1, 3, 5)
_BASELINE = 20
_MINIMUM = 15


def _view(market, index, cache):
    key = market, index
    if key not in cache:
        # Bound the retained price histories to one event's four vintages.
        if len(cache) >= len(_HORIZONS) + 1:
            del cache[next(iter(cache))]
        evidence = market.at(index)
        # at() can include a custom late cutoff on the current session.
        cache[key] = (evidence.market() if evidence.cutoff == evidence.standard_decision
                      else evidence._decision_market)
    return cache[key]


def _change(before, after):
    return 100 * (Fraction(str(after)) / Fraction(str(before)) - 1)


def _path(view, ticker, issuer, days):
    """Require contemporaneous membership and a raw quote at every scheduled close."""
    evidence = view.evidence
    if (evidence.issuers.get(ticker) != issuer or "ambiguous_listing" in evidence.blocked.get(ticker, ())
            or evidence.first[ticker] > days[0] or evidence._end[ticker] < days[-1]):
        return "issuer_unknown", None, None
    if any(not evidence.calendar_allows_fill(day) for day in days):
        return "calendar_unavailable", None, None
    if any(day not in evidence._inventory or (ticker, day) in evidence._unresolved_actions for day in days):
        return "actions_unknown", None, None
    # The first quote is a close. Its units already reflect any action on that day.
    if any(days[0] < a["ex_date"] <= days[-1] for a in evidence.actions.get(ticker, ())):
        return "corporate_action", None, None
    stock = [_raw_quote(view, ticker, day)[0] for day in days]
    if stock[0] is None:
        return "missing_previous_close", None, None
    if None in stock:
        return "missing_price", None, None
    index = [_raw_quote(view, view.benchmark, day)[0] for day in days]
    if None in index:
        return "benchmark_unavailable", stock, None
    return None, stock, index


def _baseline(market, ticker, issuer, published, cache):
    # The final prior decision fixes all twenty possible changes. A missing
    # intermediate close removes both adjacent pairs without extending the window.
    stop = bisect_left(market.sessions, published)
    if stop < 2:
        return [], []
    prior = _view(market, stop - 1, cache)
    changes, volumes = [], []
    for pair in pairwise(market.sessions[max(0, stop - _BASELINE - 1):stop]):
        _, stock, benchmark = _path(prior, ticker, issuer, pair)
        if benchmark is not None:
            changes.append(abs(_change(stock[0].close, stock[1].close)
                               - _change(benchmark[0].close, benchmark[1].close)))
            volumes.append((pair[1], stock[1].volume))
    return changes, volumes


def _relative_volume(view, ticker, first, volumes):
    # Even a share action during the reporting lag can change volume units
    # without interrupting the response-day price return.
    try:
        actions = view.actions_between(ticker, volumes[0][0], first.date)
    except ValueError:
        return None
    if any(action["kind"] in ("split", "bonus") for action in actions):
        return None
    usual = median(Fraction(volume) for _, volume in volumes)
    return float(first.volume / usual) if usual else None


def _opening(stock, index):
    # The gap and the remaining return must use the same prices as the
    # terminal decision's close comparison, including visible revisions.
    gap = _change(stock[0].close, stock[1].open)
    reference_gap = _change(index[0].close, index[1].open)
    move = _change(stock[1].open, stock[-1].close)
    reference = _change(index[1].open, index[-1].close)
    return {
        "stock_gap_pct": float(gap), "benchmark_gap_pct": float(reference_gap),
        "gap_excess_pp": float(gap - reference_gap),
        "stock_from_open_pct": float(move), "benchmark_from_open_pct": float(reference),
        "open_excess_pp": float(move - reference),
    }


def _window(market, ticker, issuer, start, horizon, cache, withheld):
    end = start + horizon - 1
    item = {
        "status": "pending", "reason": "awaiting_sessions",
        "end": market.sessions[end].isoformat() if end < len(market.sessions) else None,
        "stock_return_pct": None, "benchmark_return_pct": None, "excess_pp": None,
    }
    if end >= len(_mature_sessions(market)):
        return item, None, None, None
    if withheld or not start:
        item.update(status="unavailable", reason="disclosure_conflict" if withheld else "missing_previous_close")
        return item, None, None, None
    view = _view(market, end, cache)
    reason, stock, index = _path(view, ticker, issuer, market.sessions[start - 1:end + 1])
    opening = None
    if stock is None:
        item.update(status="unavailable", reason=reason)
    else:
        move = _change(stock[0].close, stock[-1].close)
        item.update(status="priced", reason=reason, stock_return_pct=float(move))
        if index is not None:
            reference = _change(index[0].close, index[-1].close)
            item.update(benchmark_return_pct=float(reference), excess_pp=float(move - reference))
            opening = _opening(stock, index)
    return item, stock, view, opening


def reaction_prices(market: EvidenceMarket, ticker: str, issuer: str, start: int, published: date,
                    *, cache=None, withheld=False) -> dict:
    """Measure raw 1/3/5-session returns from the close preceding the response.

    Supply the earliest local publication date and the first response session
    index. An optional empty dict shares at most four views within a review.
    """
    _require(isinstance(market, EvidenceMarket) and type(start) is int and 0 <= start < len(market.sessions)
             and type(published) is date and published <= market.sessions[start], "Invalid response period")
    _require(isinstance(ticker, str) and ticker.count(":") == 1 and isinstance(issuer, str),
             "Expected a listing and issuer")
    venue, symbol = _identity(*ticker.split(":"))
    _require(venue == market.exchange and ticker == f"{venue}:{symbol}", "Expected a canonical venue ticker")
    _label(issuer)
    if cache is None:
        cache = {}
    _require(isinstance(cache, dict), "Expected a session cache")
    changes, volumes = ([], []) if withheld else _baseline(market, ticker, issuer, published, cache)
    usual = float(median(changes)) if len(changes) >= _MINIMUM else None
    results, pairs = {}, {}
    gap = intraday = relative = None
    for horizon in _HORIZONS:
        item, stock, view, opening = _window(market, ticker, issuer, start, horizon, cache, withheld)
        pairs[str(horizon)] = opening
        results[str(horizon)] = item
        if horizon == 1 and stock is not None:
            gap = float(_change(stock[0].close, stock[1].open))
            intraday = float(_change(stock[1].open, stock[1].close))
            if usual is not None:
                relative = _relative_volume(view, ticker, stock[1], volumes)
    return {
        "horizons": results, "opening_pairs": pairs, "opening_gap_pct": gap, "open_to_close_pct": intraday,
        "usual_abs_excess_pp": usual, "relative_volume": relative, "baseline_pairs": len(changes),
    }
