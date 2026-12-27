"""Descriptive issuer concentration on a fixed set of disclosure response windows."""

from bisect import bisect_right
from collections import Counter, defaultdict
from math import isfinite
from statistics import median


class _Changes:
    """Index one return series once for all leave-one-issuer-out medians."""

    def __init__(self, observations):
        self.values = []
        self.offsets = defaultdict(list)
        self.positive = Counter()
        for value, issuer in sorted(observations):
            # How many observations of OTHER issuers precede this observation?
            offsets = self.offsets[issuer]
            offsets.append(len(self.values) - len(offsets))
            self.values.append(value)
            self.positive[issuer] += value > 0
        self.rises = self.positive.total()

    def without(self, issuer):
        offsets = self.offsets.get(issuer, ())
        count = len(self.values) - len(offsets)
        if not count:
            return 0, 0, None, None
        rises = self.rises - self.positive[issuer]

        def remaining(rank):
            # All omitted observations with at most rank surviving predecessors
            # occur before the surviving observation of this zero-based rank.
            return self.values[rank + bisect_right(offsets, rank)]

        center = remaining(count // 2)
        if count % 2 == 0:
            center = (remaining(count // 2 - 1) + center) / 2
        return count, rises, 100 * rises / count, center

    def balanced_median(self):
        if not self.values:
            return None
        # The original rank equals the number of other issuers' observations
        # before this value, plus its position within its own issuer.
        return median(median(self.values[i + offset] for i, offset in enumerate(offsets))
                      for offsets in self.offsets.values())

    def top(self):
        if not self.values:
            return None
        most = max(map(len, self.offsets.values()))
        leaders = [issuer for issuer, group in self.offsets.items() if len(group) == most]
        return {"issuer": min(leaders), "groups": most, "share_pct": 100 * most / len(self.values),
                "tied_issuers": len(leaders)}


def _ranges(issuers, summarize, keys):
    # Only retain the first issuer at each extreme, even for a large tie.
    bounds = {key: {"min": None, "max": None, "min_omitted": None, "max_omitted": None, "undefined": 0}
              for key in keys}
    for issuer in sorted(issuers):
        for key, value in summarize(issuer).items():
            result = bounds[key]
            if value is None:
                result["undefined"] += 1
                continue
            if result["min"] is None or value < result["min"]:
                result.update(min=value, min_omitted=issuer)
            if result["max"] is None or value > result["max"]:
                result.update(max=value, max_omitted=issuer)
    return {"omissions": len(issuers), **bounds}


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def concentration(rows, width: int) -> dict:
    """Summarize a preselected population, pooling tickers with the same issuer.

    Each group contributes at most one price and one excess. Missing-only
    issuers participate in the omission counts. No omission changes the original
    selection. The sorted indices take O(n log n) time and O(n) space overall.
    """
    if type(width) is not int or width not in (1, 3, 5):
        raise ValueError("Expected a reaction horizon of 1, 3 or 5 sessions")
    groups, pending, unavailable = Counter(), Counter(), Counter()
    prices, pairs = [], []
    for row in rows:
        issuer = row["issuer"]
        if not isinstance(issuer, str) or not issuer:
            raise ValueError("Missing reaction issuer")
        groups[issuer] += 1
        item = row["horizons"][str(width)]
        status = item["status"]
        price, excess = item["stock_return_pct"], item["excess_pp"]
        if status == "priced":
            if not _number(price) or (excess is not None and not _number(excess)):
                raise ValueError("Invalid reaction return")
            prices.append((price, issuer))
            if excess is not None:
                pairs.append((excess, issuer))
        elif status in ("pending", "unavailable") and price is None and excess is None:
            (pending if status == "pending" else unavailable)[issuer] += 1
        else:
            raise ValueError("Inconsistent reaction status")

    stock, benchmarked = _Changes(prices), _Changes(pairs)
    total, waiting, gaps = groups.total(), pending.total(), unavailable.total()

    def summarize(omit):
        count = total - groups[omit]
        priced, rose, rise_rate, move = stock.without(omit)
        paired, beat, beat_rate, excess = benchmarked.without(omit)
        return {
            "groups": count, "pending": waiting - pending[omit], "unavailable": gaps - unavailable[omit],
            "priced": priced, "missing_price": count - priced, "paired": paired,
            "missing_benchmark": priced - paired,
            "rose": rose, "beat_benchmark": beat, "rise_rate_pct": rise_rate, "beat_rate_pct": beat_rate,
            "median_return_pct": move, "median_excess_pp": excess,
        }

    full = summarize(None)
    return {
        **full, "issuers": len(groups), "priced_issuers": len(stock.offsets),
        "paired_issuers": len(benchmarked.offsets),
        "top_priced": stock.top(), "top_paired": benchmarked.top(),
        "issuer_balanced": {"median_return_pct": stock.balanced_median(),
                            "median_excess_pp": benchmarked.balanced_median()},
        "leave_one_issuer_out": _ranges(groups, summarize, full),
    }
