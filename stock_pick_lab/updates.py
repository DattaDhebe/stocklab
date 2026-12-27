"""Describe local issuer disclosures available at an original screening decision."""

from collections import defaultdict
from datetime import timedelta
from statistics import fmean

from .evidence import EvidenceMarket, _latest_disclosure, _require
from .research import Market


def _empty(*reasons):
    return {
        "filing": None, "filing_age_days": None, "filing_signal": None,
        "news": None, "news_signal": None, "reasons": list(reasons),
    }


def _sign(value):
    return (value > 0) - (value < 0)


def _filing(result, reports, facts, day, zone, report_days):
    reasons = result["reasons"]
    if not reports:
        reasons.append("filing_absent")
        return
    end = max(reports)
    current = _latest_disclosure(reports[end])
    if current is None:
        reasons.append("filing_conflict")
        return
    reviewed = current[0]
    age = (day - reviewed.astimezone(zone).date()).days
    result["filing_age_days"] = age
    # Evidence also enforces a hard age limit measured from the period end.
    if age > report_days or facts is None:
        reasons.append("filing_old")
        return
    report = result["filing"] = dict(facts)
    try:
        prior_end = end.replace(year=end.year - 1)
    except ValueError:
        prior_end = None
    if prior_end in reports:
        prior = _latest_disclosure(reports[prior_end])
        if prior is None:
            reasons.append("filing_prior_conflict")
            return
        # A late restatement can change growth without renewing the current report.
        if prior[0] > reviewed and any(report[k] is not None for k in
                                       ("revenue_growth_yoy", "net_profit_change_yoy")):
            report["comparison_known_at"] = prior[0].isoformat()
    revenue, profit = report["revenue_growth_yoy"], report["net_profit_change_yoy"]
    if revenue is None or profit is None:
        reasons.append("filing_not_comparable")
        return
    result["filing_signal"] = _sign(revenue) if _sign(revenue) == _sign(profit) else 0


def _news(result, events, cutoff, news_days):
    window = timedelta(days=news_days)
    scores = []
    secondary = 0
    for history in events.values():
        # Resolve the whole chain. Filtering revisions first could resurrect a
        # re-dated story or make a correction appear to be its initial version.
        latest = _latest_disclosure(history)
        if latest is None:
            if any(cutoff - terms["published_at"] < window for _, _, terms in history):
                result["reasons"].append("news_conflict")
                return
            continue
        known, terms = latest
        if cutoff - terms["published_at"] < window:
            scores.append((known, terms["score"]))
            secondary += "verification_received_at" in terms
    if not scores:
        result["reasons"].append("news_absent")
        return
    mean = fmean(score for _, score in scores)
    result["news"] = {"count": len(scores), "mean": mean,
                      "known_at": max(known for known, _ in scores).isoformat()}
    if secondary:
        result["news"]["with_secondary_receipt"] = secondary
    result["news_signal"] = _sign(mean)


def disclosure_updates(market: Market, index: int, *, report_days: int, news_days: int) -> dict[str, dict]:
    """Include every visible listing, irrespective of its technical eligibility.

    Filing age counts exchange-local dates since review, up to and including
    report_days. News covers the trailing news_days times 24 hours by publication.
    A zero signal means mixed or neutral observations. Unknown signals are null.
    """
    _require(type(index) is int and 0 <= index < len(market.sessions), "Invalid session index")
    _require(type(report_days) is int and 1 <= report_days <= 730, "Use report_days from 1 to 730")
    _require(type(news_days) is int and 1 <= news_days <= 90, "Use news_days from 1 to 90")
    if not isinstance(market, EvidenceMarket):
        return {key: _empty("disclosures_unavailable") for key, first in market.first.items()
                if first <= market.sessions[index]}

    view = market.at(index)
    filings, news = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(list))
    mismatches = set()
    # The manifest validates publication <= receipt <= review (filings).
    # The projection waits for both receipts whenever a second source was supplied.
    for ticker, issuer, kind, known, identity, revision, terms in view._events:
        if view.issuers.get(ticker) != issuer:
            mismatches.add(ticker)
            continue
        groups = filings if kind == "filings" else news
        groups[ticker][identity].append((known, revision, terms))

    updates = {}
    for ticker in view.first:
        if ticker not in view.issuers or {"ambiguous_listing", "issuer_conflict"}.intersection(
                view.blocked.get(ticker, ())):
            updates[ticker] = _empty("issuer_conflict")
            continue
        row = updates[ticker] = _empty()
        if ticker in mismatches:
            row["reasons"].append("issuer_conflict")
        _filing(row, filings[ticker], view.facts[ticker]["filing"], view.as_of,
                view._source.zone, report_days)
        _news(row, news[ticker], view.cutoff, news_days)
    return updates
