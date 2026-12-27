"""Describe local issuer disclosures available at an original screening decision."""

from statistics import fmean

from .evidence import EvidenceMarket, _recent_news, _require
from .research import Market


def _empty(*reasons):
    return {
        "filing": None, "filing_age_days": None, "filing_signal": None,
        "news": None, "news_signal": None, "reasons": list(reasons),
    }


def _sign(value):
    return (value > 0) - (value < 0)


def _filing(result, view, ticker, report_days):
    reasons = result["reasons"]
    reports = view._filings.get(ticker)

    def conflict(period, prefix):
        reasons.append(prefix + "conflict")
        if problem := view._disclosure_issues.get((ticker, view.issuers[ticker], "filings", period)):
            known, reason = problem
            reasons.append(prefix + reason)
            result["filing_issue_known_at"] = known.isoformat()

    if not reports:
        reasons.append("filing_absent")
        return
    end = max(reports)
    current = reports[end]
    if current is None:
        conflict(end, "filing_")
        return
    reviewed = current[0]
    age = (view.as_of - reviewed.astimezone(view._source.zone).date()).days
    result["filing_age_days"] = age
    facts = view.facts[ticker]["filing"]
    # Evidence also enforces a hard age limit measured from the period end.
    if age > report_days or facts is None:
        reasons.append("filing_old")
        return
    report = result["filing"] = dict(facts)
    try:
        prior_end = end.replace(year=end.year - 1)
    except ValueError:
        prior_end = None
    if prior_end in reports and reports[prior_end] is None:
        conflict(prior_end, "filing_prior_")
        return
    revenue, profit = report["revenue_growth_yoy"], report["net_profit_change_yoy"]
    if revenue is None or profit is None:
        reasons.append("filing_not_comparable")
        return
    result["filing_signal"] = _sign(revenue) if _sign(revenue) == _sign(profit) else 0


def _news(result, events, cutoff, news_days):
    scores = _recent_news(events, cutoff, news_days)
    if scores is None:
        result["reasons"].append("news_conflict")
        return
    if not scores:
        result["reasons"].append("news_absent")
        return
    mean = fmean(terms["score"] for _, terms in scores)
    secondary = sum("verification_received_at" in terms for _, terms in scores)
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
    updates = {}
    for ticker in view.first:
        if ticker not in view.issuers or {"ambiguous_listing", "issuer_conflict"}.intersection(
                view.blocked.get(ticker, ())):
            updates[ticker] = _empty("issuer_conflict")
            continue
        row = updates[ticker] = _empty()
        if ticker in view._issuer_mismatches:
            row["reasons"].append("issuer_conflict")
        _filing(row, view, ticker, report_days)
        _news(row, view._news.get(ticker, ()), view.cutoff, news_days)
    return updates
