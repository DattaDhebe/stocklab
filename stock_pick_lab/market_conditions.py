"""Retrospective two-index and breadth checks at a single venue decision."""

from collections import Counter
from decimal import Decimal
from itertools import pairwise
from math import log
from statistics import fmean, pstdev

from .arithmetic import research_arithmetic
from .data import _valid_ohlc, _valid_volume
from .evidence import Evidence, EvidenceMarket, _require
from .peer_context import _panel
from .research import _mean_order
from .validation import _digest

_SESSIONS = 253
_PERIODS = (50, 200)


def _above(values, period, mean):
    return _mean_order(values, 1, period, values[-1], mean) > 0


def _volatility(prices):
    pct = 100 * pstdev(log(b / a) for a, b in pairwise(prices))
    # A rounded price ratio can reverse a strict comparison. Near a boundary
    # recompute the statistic before classifying, without a tolerance band.
    if min(abs(pct - 1.5), abs(pct - 2)) < 1e-10:
        with research_arithmetic():
            moves = [(b / a).ln() for a, b in pairwise(Decimal(str(p)) for p in prices)]
            mean = sum(moves) / 20
            pct = 100 * (sum((x - mean) ** 2 for x in moves) / 20).sqrt()
            return float(pct), "high" if pct > 2 else "elevated" if pct > Decimal("1.5") else "normal"
    return pct, "high" if pct > 2 else "elevated" if pct > 1.5 else "normal"


def _index(ticker, days, closes):
    missing = next((str(d) for d in days if d not in closes), None) if ticker else None
    result = {"ticker": ticker, "sessions": len(closes), "first_missing": missing,
              "close": None, "sma50": None, "sma200": None, "above_sma50": None, "above_sma200": None,
              "log_volatility_20_pct": None, "volatility_band": None}
    if not ticker or missing or len(days) < _SESSIONS:
        return result
    values = [closes[d] for d in days]
    result["close"] = values[-1]
    for period in _PERIODS:
        mean = fmean(values[-period:])
        result[f"sma{period}"] = mean
        result[f"above_sma{period}"] = _above(values, period, mean)
    result["log_volatility_20_pct"], result["volatility_band"] = _volatility(values[-21:])
    return result


def _breadth(prefix):
    # Include even weak trends and flat prices. Using shortlisted names would
    # make the market check depend on its own result.
    histories, excluded = _panel(prefix, lookback=_SESSIONS)
    measured = len(histories)
    result = {"population": len(prefix.first), "measured": measured,
              "excluded": dict(Counter(excluded.values()))}
    for period in _PERIODS:
        count = sum(_above(values, period, fmean(values[-period:])) for values in histories.values())
        result[f"above_sma{period}"] = count
        result[f"sma{period}_pct"] = 100 * count / measured if measured else None
    return result


def market_conditions(market: EvidenceMarket, index: int) -> dict:
    """Evaluate the indicated observation session. Callers select the signal lag."""
    _require(isinstance(market, EvidenceMarket) and type(index) is int and 0 <= index < len(market.sessions),
             "Use a scheduled session in dated evidence")
    prefix = market.at(index)
    # A late review of the final session must not change the historical decision.
    if prefix.cutoff > prefix.standard_decision:
        prefix = Evidence(prefix._source, prefix.as_of, None)
    days = prefix.sessions[-_SESSIONS:]
    roles = {"benchmark": prefix.benchmark, "market_index": prefix.market_index}
    closes = {ticker: {} for ticker in roles.values()}
    for bar in reversed(prefix.raw_bars):
        if bar.date < days[0]:
            break
        if bar.key in closes and _valid_ohlc(bar) and _valid_volume(bar.volume):
            closes[bar.key][bar.date] = bar.close
    indices = {role: _index(key, days, closes[key]) for role, key in roles.items()}
    breadth = _breadth(prefix)

    unavailable, refused = [], []
    if len(days) < _SESSIONS:
        unavailable.append("insufficient_sessions")
    if not prefix.calendar_current or prefix.calendar_history_gap(_SESSIONS):
        unavailable.append("calendar_unavailable")
    if any(d not in prefix._inventory for d in days):
        unavailable.append("actions_unreviewed")
    for role, row in indices.items():
        if row["ticker"] is None:
            unavailable.append(f"{role}_missing")
        elif row["first_missing"]:
            unavailable.append(f"{role}_gap")
        if row["close"] is None:
            continue
        for period in _PERIODS:
            if not row[f"above_sma{period}"]:
                refused.append(f"{role}_not_above_sma{period}")
        band = row["volatility_band"]
        if band != "normal":
            refused.append(f"{role}_{band}_volatility")
    if not breadth["measured"]:
        unavailable.append("breadth_unavailable")
    else:
        for period in _PERIODS:
            if 2 * breadth[f"above_sma{period}"] < breadth["measured"]:
                refused.append(f"breadth_below_half_sma{period}")

    report = {
        "kind": "market_conditions", "version": 1, "lookback": _SESSIONS,
        "exchange": prefix.exchange, "as_of": str(prefix.as_of), "cutoff": prefix.cutoff.isoformat(),
        "input_id": prefix.input_id, "synthetic": prefix.synthetic,
        "historical_only": True, "trading_authority": False,
        "status": "unavailable" if unavailable else "refused" if refused else "allowed",
        "reasons": unavailable + refused, "indices": indices, "breadth": breadth,
    }
    return {**report, "digest": _digest(report)}
