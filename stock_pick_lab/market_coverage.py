"""Describe unavailable observations without changing a market decision or filling a price."""

from collections import Counter, deque
from decimal import Decimal
from hashlib import sha256

from .economics import _cash_arithmetic
from .evidence import _require
from .sale_labels import _plain
from .validation import _digest, _encode

_OUTCOMES = ("breadth_failed", "observed_index_failed", "index_unknown", "insufficient_evidence")


def diagnose(observation):
    """Use only the original observation, including evidence known at its own cutoff."""
    if observation["status"] != "unavailable":
        return None
    _require(observation["digest"] == _digest({k: v for k, v in observation.items() if k != "digest"}),
             "Changed market observation for coverage")
    breadth, reasons = observation["breadth"], observation["reasons"]
    n = breadth["measured"]
    _require(type(n) is int and n >= 0 and (n == 0) == ("breadth_unavailable" in reasons)
             and n + sum(breadth["excluded"].values()) == breadth["population"],
             "Inconsistent market breadth population")
    weak = False
    for period in (50, 200):
        above = breadth[f"above_sma{period}"]
        _require(type(above) is int and 0 <= above <= n
                 and (2 * above < n) == (f"breadth_below_half_sma{period}" in reasons),
                 "Inconsistent market breadth count or reason")
        weak |= 2 * above < n

    # Breadth alone can establish failure even if both index series have gaps.
    # When it passes, an available index can still settle the question.
    if not n or {"insufficient_sessions", "calendar_unavailable", "actions_unreviewed"}.intersection(reasons):
        outcome = "insufficient_evidence"
    else:
        indices = observation["indices"].values()
        _require(any(i["ticker"] is None or i["first_missing"] for i in indices),
                 "Expected an index gap for unavailable market evidence")
        failed = any(i["close"] is not None and (not i["above_sma50"] or not i["above_sma200"]
                                                or i["volatility_band"] != "normal") for i in indices)
        outcome = "breadth_failed" if weak else "observed_index_failed" if failed else "index_unknown"
    return {"outcome": outcome, "observation_digest": observation["digest"],
            "as_of": observation["as_of"], "reasons": reasons.copy(), "measured": n,
            "above_sma50": breadth["above_sma50"], "above_sma200": breadth["above_sma200"]}


def totals(counts, unavailable):
    groups = {name: counts[name] for name in _OUTCOMES}
    _require(sum(groups.values()) == unavailable, "Unreconciled unavailable market checks")
    return {"unavailable": unavailable, "by_outcome": groups, "changes_decisions": False,
            "index_coverage_extended": False}


@_cash_arithmetic()
def _original_sales(original, missing, audit):
    """Partition only the completed original sales already reconciled by market attribution."""
    groups = {name: {"completed": 0, "wins": 0, "net_pnl": Decimal(0)} for name in _OUTCOMES}
    amounts = {}
    for row in original.sales:
        key = row["signal_date"], row["ticker"], row["issuer"]
        if key not in missing:
            continue
        _require(key not in amounts, "Repeated original sale for one market decision")
        group = groups[missing[key]["outcome"]]
        group["completed"] += 1
        group["wins"] += row["net_pnl"] > 0
        group["net_pnl"] += row["net_pnl"]
        amounts[key] = _plain(row["net_pnl"])
    _require(audit["reconciled"] and audit["decisions"]["unavailable"] == len(missing)
             and len(amounts) == audit["unavailable"]["completed"]
             and sum(g["wins"] for g in groups.values()) == audit["unavailable"]["wins"]
             and sum(g["net_pnl"] for g in groups.values()) == -Decimal(audit["cash"]["unavailable_effect"]),
             "Unreconciled original sales for unavailable market evidence")
    for group in groups.values():
        group["net_pnl"] = _plain(group["net_pnl"])
    return groups, amounts


def proposal_coverage(missing, proposals, original, audit, limit):
    """Explain scheduled proposals separately from the original account's purchases."""
    unavailable = {k for k, row in proposals.items() if row["status"] == "unavailable"}
    _require(missing.keys() == unavailable, "Unmatched coverage for market proposals")
    counts = Counter(row["outcome"] for row in missing.values())
    sales, amounts = _original_sales(original, missing, audit) if audit is not None else (None, {})
    digest, details = sha256(), deque(maxlen=limit)
    for key in sorted(missing, key=lambda k: (k[0], proposals[k]["rank"])):
        proposal, gap = proposals[key], missing[key]
        _require(proposal["as_of"] == gap["as_of"] and proposal["reasons"] == gap["reasons"],
                 "Market coverage differs from the original decision")
        row = {"signal_date": key[0], "ticker": key[1], "issuer": key[2], "rank": proposal["rank"],
               **gap, "reasons": gap["reasons"].copy(), "original_net_pnl": amounts.get(key)}
        digest.update(_encode(row) + b"\n")
        details.append(row)
    return {**totals(counts, len(unavailable)), "original_sales": sales,
            "digest": digest.hexdigest(), "details": list(details), "omitted": len(missing) - len(details)}
