"""Market and correlated-peer momentum known at the preceding close."""

from collections import Counter, defaultdict
from heapq import nsmallest
from itertools import pairwise
from math import fsum, hypot, log
from statistics import fmean, median

from .data import _valid_ohlc, _valid_volume
from .evidence import EvidenceMarket, _require

_HISTORY = 252
_MIN_MARKET = 100
_RETURNS = 126
_MOVE = 20
_PEERS = 10


def _panel(prefix, *, lookback=_HISTORY):
    """Collect active, action-free listings before ranking or liquidity selection."""
    days = prefix.sessions[-lookback:]
    if len(days) < lookback:
        return {}, dict.fromkeys(prefix.first, "short_history")
    if not prefix.calendar_current or prefix.calendar_history_gap(lookback):
        return {}, dict.fromkeys(prefix.first, "calendar_history_gap")
    if any(day not in prefix._inventory for day in days):
        return {}, dict.fromkeys(prefix.first, "actions_unknown")

    # Exclude every simultaneously eligible symbol for a duplicated issuer.
    # Never let missing observations choose one share class over another.
    listings = defaultdict(set)
    for key, issuer, _, _, end, eligible, *_ in prefix._listings:
        if eligible and end >= days[-1]:
            listings[issuer].add(key)
    actions = {key for key, items in prefix.actions.items() if items[-1]["ex_date"] >= days[0]}
    actions.update(key for key, day in prefix._unresolved_actions if day >= days[0])
    prices, excluded = {}, {}
    for key, first in prefix.first.items():
        flags = prefix.blocked.get(key, ())
        if key not in prefix.issuers:
            excluded[key] = "listing_unknown"
        elif "ambiguous_listing" in flags:
            excluded[key] = "ambiguous_listing"
        elif "listing_ineligible" in flags:
            excluded[key] = "listing_ineligible"
        elif len(listings[prefix.issuers[key]]) > 1:
            excluded[key] = "duplicate_issuer"
        elif first > days[0]:
            excluded[key] = "short_history"
        elif key in actions:
            excluded[key] = "corporate_action"
        else:
            prices[key] = [None] * lookback

    # Evidence resolves revisions and identity conflicts before emitting its
    # date-ordered raw bars. An unresolved day leaves an explicit hole here.
    offsets = {day: i for i, day in enumerate(days)}
    for bar in reversed(prefix.raw_bars):
        if bar.date < days[0]:
            break
        key = bar.key
        if key in prices:
            valid = _valid_ohlc(bar) and _valid_volume(bar.volume)
            if not valid or not bar.volume:
                excluded[key] = "inactive_session" if valid else "history_gap"
                del prices[key]
            else:
                prices[key][offsets[bar.date]] = bar.close
    for key, values in prices.items():
        if None in values:
            excluded[key] = "history_gap"
    return {key: values for key, values in prices.items() if key not in excluded}, excluded


def _profile(prices):
    # The final correlation price is also the opening reference for the
    # following 20-session close-to-close return. Those moves never select peers.
    window = prices[-(_RETURNS + _MOVE + 1):-_MOVE]
    moves = [log(b / a) for a, b in pairwise(window)]
    if min(moves) == max(moves):
        return None
    mean = fmean(moves)
    centered = [x - mean for x in moves]
    length = hypot(*centered)
    return tuple(x / length for x in centered)


def _neighbors(key, profiles):
    # Dot products of centered unit vectors equal Pearson correlations.
    target = profiles.get(key)
    if target is None:
        return []

    def candidates():
        for other, profile in profiles.items():
            if other != key and profile is not None:
                score = fsum(x * y for x, y in zip(target, profile, strict=True))
                if score > 0:
                    yield -score, other

    peers = nsmallest(_PEERS, candidates())
    return [ticker for _, ticker in peers] if len(peers) == _PEERS else []


def _feature(move):
    return min(3., max(-3., move / .05))


def peer_context(market: EvidenceMarket, index: int, targets: dict[str, str]) -> dict:
    """Describe original target identities using only the preceding decision.

    The market median includes the target. Peer medians exclude the target
    and require ten positive correlations. Constant paths can inform market
    breadth but cannot establish a correlation.
    """
    _require(isinstance(market, EvidenceMarket) and type(index) is int and 0 <= index < len(market.sessions),
             "Expected a signal session in dated evidence")
    _require(isinstance(targets, dict) and all(type(k) is str and k and type(v) is str and v
                                              for k, v in targets.items()), "Expected ticker to issuer mapping")
    prefix = market.at(index - 1) if index else None
    prices, excluded = _panel(prefix) if prefix else ({}, {})
    moves = {k: (p[-1] - p[-_MOVE - 1]) / p[-_MOVE - 1] for k, p in prices.items()}
    broad = median(moves.values()) if len(moves) >= _MIN_MARKET else None
    rows, profiles = {}, None
    for key, issuer in targets.items():
        row = rows[key] = {"issuer": issuer, "market_feature": None, "peer_feature": None,
                           "peer_return": None, "peers": [], "reason": None}
        if prefix is None:
            row["reason"] = "no_previous_close"
        elif key in excluded:
            row["reason"] = excluded[key]
        elif key not in prices:
            row["reason"] = "listing_unknown"
        elif prefix.issuers[key] != issuer:
            row["reason"] = "issuer_mismatch"
        elif broad is None:
            row["reason"] = "insufficient_market"
        else:
            row["market_feature"] = _feature(broad)
            if profiles is None:
                profiles = {k: _profile(p) for k, p in prices.items()}
            peers = _neighbors(key, profiles)
            if peers:
                peer = median(moves[k] for k in peers)
                row.update(peers=peers, peer_return=peer, peer_feature=_feature(peer - broad))
            else:
                row["reason"] = "insufficient_peers"
    return {"through": prefix.as_of.isoformat() if prefix else None, "eligible": len(moves),
            "exclusions": dict(Counter(excluded.values())), "market_return": broad, "listings": rows}
