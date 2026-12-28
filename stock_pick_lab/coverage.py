"""Audit gaps in the supplied data at each historical decision time."""

from collections import Counter

from .data import _valid_ohlc, _valid_volume
from .evidence import EvidenceMarket
from .research import LOOKBACK

_DECISION_GAPS = {
    "missing_session", "history_gap", "benchmark_gap", "invalid_ohlc", "invalid_volume",
    "price_conflict", "price_withdrawn",
    "issuer_conflict", "listing_unknown", "ambiguous_listing", "action_identity_unknown",
    "action_review_stale", "dividend_reference_missing", "actions_unknown",
    "calendar_expired", "calendar_unavailable", "calendar_history_gap",
}


def decision_gap(market, index, candidates, selected):
    """Audit the original information set even when later data fills every hole."""
    reasons = set()
    if not candidates:
        reasons.add("empty_population")
    lookback = getattr(market, "lookback", LOOKBACK)
    if index + 1 < lookback:
        reasons.add("insufficient_warmup")
    visible = market.series
    evidence = isinstance(market, EvidenceMarket)
    if evidence:
        prefix = market.at(index)
        visible = prefix.received
        # These reviews apply to the venue, including dates with no eligible members.
        if not prefix.calendar_current:
            session = prefix._source.calendar[prefix.sessions[-1]]
            reasons.add("calendar_expired" if session.calendar_end <= prefix.cutoff else "calendar_unavailable")
        if prefix.calendar_history_gap(lookback):
            reasons.add("calendar_history_gap")
        if any(day not in prefix._inventory for day in prefix.sessions[-lookback:]):
            reasons.add("actions_unknown")
    if market.benchmark:
        benchmark = visible.get(market.benchmark, {})
        # A manifest supplies receipt timestamps here, a plain market supplies raw bars.
        for day in market.sessions[max(0, index - 63):index + 1]:
            bar = benchmark.get(day)
            if bar is None or (not evidence and (not _valid_ohlc(bar) or not _valid_volume(bar.volume))):
                reasons.add("benchmark_gap")
                break
    affected = 0
    for row in candidates:
        listing_reasons = row.get("reasons", ())
        missing = _DECISION_GAPS.intersection(listing_reasons)
        # Expired or explicitly ineligible listings need no prices for a new signal.
        if "listing_ineligible" in listing_reasons and "ambiguous_listing" not in missing:
            continue
        if missing:
            affected += 1
            reasons.update(missing)
    if reasons:
        return {"date": market.sessions[index].isoformat(), "selected": selected,
                "affected_listings": affected, "reasons": sorted(reasons)}
    return None


def decision_coverage(count, gaps, *, open_dates=None):
    abstentions = sum(g["selected"] == 0 for g in gaps)
    unrecorded = sum(g["selected"] is None for g in gaps)
    pending = sum(g["date"] in open_dates for g in gaps) if open_dates else 0
    return {
        "scope": "supplied_listings", "dates_with_gaps": len(gaps),
        "dates_without_detected_gaps": count - len(gaps),
        "abstentions_with_gaps": abstentions, "dates_with_picks_and_gaps": len(gaps) - abstentions - unrecorded,
        "missed_dates_with_gaps": unrecorded - pending,
        **({"open_dates_with_gaps": pending} if open_dates is not None else {}),
        "dates_by_reason": dict(Counter(code for gap in gaps for code in gap["reasons"])),
        "gaps": gaps,
    }
