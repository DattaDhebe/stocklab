"""Compare frozen cash rankings on the same dated, independently sized proposals."""

from collections import Counter
from datetime import date
from fractions import Fraction
from itertools import accumulate, groupby
from math import hypot, isclose, isfinite

from .cash_leaders import FirstChoices, check_first_choices, freeze
from .cash_metrics import _CONTROLS, _ERRORS, _SUPPORT, _orders, _Scores, error_summary
from .evidence import _require

_COUNTS = ("mature_dates", "empty_dates", "unscored_dates", "scored_dates", "mixed_dates",
           "possible_mixed_dates", "orders", "winners", "nonwinners", "unknown", "changed_leader_dates")
_CHOICES = ("idle_dates", "single_dates", "choice_dates", "missed_winners")


def _ranks(scores):
    """Twice the one-based midrank, so tied pairs receive exactly half credit."""
    result = {}
    for _, keys in groupby(sorted(scores, key=scores.get), key=scores.get):
        block = list(keys)
        result.update(dict.fromkeys(block, 2 * len(result) + len(block) + 1))
    return result


def _range(ranks, winners, unknown, difference):
    # With k winners, twice the Mann-Whitney statistic is twice their rank
    # sum less k(k+1). In a paired contrast that second term cancels. For
    # each k, the lowest and highest unknown contributions are sufficient.
    base = sum(ranks[t] for t in winners)
    extra = sorted(ranks[t] for t in unknown)
    low, high = [], []
    sums = zip(accumulate(extra, initial=base), accumulate(reversed(extra), initial=base))
    for k, (a, b) in enumerate(sums, len(winners)):
        pairs = k * (len(ranks) - k)
        if pairs:
            offset = 0 if difference else k * (k + 1)
            low.append(Fraction(a - offset, 2 * pairs))
            high.append(Fraction(b - offset, 2 * pairs))
    return min(low), max(high)


def _extreme(required, optional, upper):
    # One-class dates can drop out. For any fixed number of additional
    # mixed dates, the best subset is a prefix sorted by that endpoint.
    total = sum(required, Fraction())
    values = accumulate(sorted(optional, reverse=upper), initial=total)
    return float((max if upper else min)(s / n for n, s in enumerate(values, len(required)) if n))


class _Comparison:
    def __init__(self):
        self.known = []
        self.required = []
        self.optional = []

    def add(self, ranks, observed, winners, unknown, difference):
        if observed is not None:
            self.known.append(observed)
        interval = _range(ranks, winners, unknown, difference)
        (self.optional if observed is None else self.required).append(interval)

    def report(self):
        bounds = None
        if self.required or self.optional:
            bounds = [_extreme([v[i] for v in self.required], [v[i] for v in self.optional], i == 1)
                      for i in range(2)]
        return {"within_date_auc": float(sum(self.known) / len(self.known)) if self.known else None,
                "bounds": bounds}


def _label(a, b):
    if any(v is not None and v <= 0 for v in (a, b)):
        return False
    return True if a is not None and b is not None else None


class CashOrdering:
    """A descriptive full-pool comparison, independent of original shortlist decisions."""

    def __init__(self, challenger):
        _require(challenger in ("participation", "two_stage"), "Unknown cash comparison")
        self.challenger = challenger
        self.last = None
        self.counts = Counter()
        self.choices = {name: Counter() for name in ("direct", challenger)}
        self.scores = {name: _Comparison() for name in (*self.choices, "difference")}
        self.common = {cost: _Scores(challenger) for cost in ("normal", "doubled")}
        self.first = FirstChoices(challenger)

    def add(self, day, normal, doubled, *, frozen=None):
        _require(type(day) is date and (self.last is None or day > self.last), "Expected ordered ranking dates")
        a, b = [{row["ticker"]: item for row, item in zip(rows, _orders(rows, self.challenger), strict=True)}
                for rows in (normal, doubled)]
        _require(a.keys() == b.keys() and all(a[t].rank == b[t].rank for t in a),
                 "Cash rankings require the same proposals under both costs")
        common = [t for t in a if a[t].status != "unallocated" and b[t].status != "unallocated"]
        sizes = {row["ticker"]: row["quantity"] for row in doubled}
        decision = freeze(day, self.challenger, (
            (t, a[t].rank, row["quantity"], sizes[t], a[t].forecasts, b[t].forecasts)
            for row in normal for t in (row["ticker"],)
        ))
        _require(frozen is None or frozen == decision, "First choices changed after projection")
        self.first.add(decision, common, a, b)
        self.last = day
        self.counts["mature_dates"] += 1
        if not common:
            self.counts["empty_dates"] += 1
            return
        # Freeze membership at sizing. Each cost scores its own observed
        # outcomes even when the other cost cannot supply a full ranking.
        self.common["normal"].add(a[t] for t in common)
        self.common["doubled"].add(b[t] for t in common)
        if any(a[t].forecasts is None or b[t].forecasts is None for t in common):
            self.counts["unscored_dates"] += 1
            return
        scores = {name: {t: min(a[t].forecasts[name], b[t].forecasts[name]) for t in common}
                  for name in self.choices}
        leaders = []
        for name, series in scores.items():
            positive = [t for t in series if series[t] > 0]
            self.choices[name][_CHOICES[min(len(positive), 2)]] += 1
            leader = decision["leaders"][name]
            leaders.append(leader["ticker"] if leader["positive"] else None)
        labels = {t: _label(a[t].cash, b[t].cash) for t in common}
        winners = [t for t in common if labels[t] is True]
        unknown = [t for t in common if labels[t] is None]
        losses = len(common) - len(winners) - len(unknown)
        self.counts.update(scored_dates=1, orders=len(common), winners=len(winners), unknown=len(unknown),
                           nonwinners=losses, changed_leader_dates=int(leaders[0] != leaders[1]))
        for name, series in scores.items():
            self.choices[name]["missed_winners"] += sum(series[t] <= 0 for t in winners)
        if len(common) < 2 or len(winners) == len(common) or losses == len(common):
            return
        self.counts["possible_mixed_dates"] += 1
        observed = dict.fromkeys(self.scores)
        if winners and losses:
            self.counts["mixed_dates"] += 1
            for name, series in scores.items():
                known = _ranks({t: value for t, value in series.items() if labels[t] is not None})
                observed[name] = _range(known, winners, [], False)[0]
            observed["difference"] = observed[self.challenger] - observed["direct"]
        ranks = {name: _ranks(series) for name, series in scores.items()}
        ranks["difference"] = {t: ranks[self.challenger][t] - ranks["direct"][t] for t in common}
        for name, comparison in self.scores.items():
            comparison.add(ranks[name], observed[name], winners, unknown, name == "difference")

    def report(self):
        data = {k: self.counts[k] for k in _COUNTS}
        data["first_choices"] = self.first.report()
        data["common_errors"] = {cost: error_summary(stats.report()) for cost, stats in self.common.items()}
        for name, comparison in self.scores.items():
            data[name] = comparison.report()
            if name in self.choices:
                data[name].update({k: self.choices[name][k] for k in _CHOICES})
        return data


def _counts(data, keys):
    _require(isinstance(data, dict) and all(type(data.get(k)) is int and data[k] >= 0 for k in keys),
             "Invalid cash ranking counts")


def _check_errors(item, pool, challenger, nonempty):
    _counts(item, _SUPPORT)
    _require(set(item) == {*_SUPPORT, *_ERRORS}, "Unexpected cash error fields")
    total, scored, days, multi, _, _ = (item[key] for key in _SUPPORT)

    # Missing predictions and missing outcomes may overlap. Reconcile the
    # four disjoint groups against the full pool, including excluded rows.
    def groups(data):
        n, paired, _, _, absent, pending = (data[k] for k in _SUPPORT)
        both = paired + absent + pending - n
        return paired, absent - both, pending - both, both

    _require(nonempty <= total and bool(days) == bool(scored) and nonempty - days <= total - scored
             and multi <= days <= min(nonempty, pool["scored_dates"])
             and multi <= pool["multi_order_dates"] and days + multi <= scored and (multi or days == scored)
             and all(0 <= part <= whole for part, whole in zip(groups(item), groups(pool), strict=True)),
             "Inconsistent common cash coverage")
    models = {*_CONTROLS, challenger}
    _require(all(isinstance(item[k], dict) and set(item[k]) == models for k in _ERRORS),
             "Unexpected cash error models")
    for name in models:
        values = [item[k][name] for k in _ERRORS]
        if not days:
            _require(all(v is None for v in values), "Unexpected errors without cash scores")
            continue
        overall, level, within = values
        _require(all(type(v) is float and isfinite(v) and v >= 0 for v in values)
                 and (multi or within == 0) and isclose(overall, hypot(level, within), rel_tol=1e-14),
                 "Inconsistent daily cash errors")
    if total == pool["positive_quantity"]:
        _require(item == error_summary(pool), "Common cash errors disagree with identical pool")


def _check_common(row, pools, challenger):
    common = row["common_errors"]
    _require(isinstance(common, dict) and set(common) == {"normal", "doubled"}, "Expected both cash error reports")
    a, b = common["normal"], common["doubled"]
    for item, pool in zip((a, b), pools, strict=True):
        _check_errors(item, pool, challenger, row["mature_dates"] - row["empty_dates"])
    unranked = a["positive_quantity"] - row["orders"]
    _require(a["positive_quantity"] == b["positive_quantity"]
             and bool(unranked) == bool(row["unscored_dates"])
             and row["unscored_dates"] <= min(unranked, a["missing_forecast"] + b["missing_forecast"])
             and max(a["missing_forecast"], b["missing_forecast"]) <= unranked
             and row["unknown"] <= a["missing_outcome"] + b["missing_outcome"],
             "Common cash errors disagree with ranking coverage")


def checked_ordering(window, challenger):
    """Check the summary against both complete cost reports before rendering it."""
    row = window.get("ordering")
    _counts(row, _COUNTS)
    dates, scored, mixed = row["mature_dates"], row["scored_dates"], row["mixed_dates"]
    possible, unknown = row["possible_mixed_dates"], row["unknown"]
    _require(dates == window["states"].get("mature", 0) == window["normal"]["dates"] == window["doubled"]["dates"]
             and dates == scored + row["empty_dates"] + row["unscored_dates"]
             and row["orders"] == row["winners"] + row["nonwinners"] + unknown
             and bool(scored) == bool(row["orders"]) and scored + possible <= row["orders"]
             and mixed <= min(row["winners"], row["nonwinners"])
             and mixed <= possible <= min(scored, mixed + unknown) and row["changed_leader_dates"] <= scored,
             "Inconsistent cash ranking coverage")
    pools = [window[c]["full_pool"] for c in ("normal", "doubled")]
    _require(all(row["orders"] <= p["positive_quantity"] - p["missing_forecast"] for p in pools)
             and unknown <= sum(p["missing_outcome"] for p in pools)
             and row["unscored_dates"] <= sum(p["missing_forecast"] for p in pools),
             "Ranking coverage exceeds the cash pool")
    _require(set(row) == {*_COUNTS, "direct", challenger, "difference", "common_errors", "first_choices"},
             "Unexpected cash ranking fields")
    _check_common(row, pools, challenger)
    for name in ("direct", challenger, "difference"):
        item = row[name]
        keys = () if name == "difference" else _CHOICES
        _counts(item, keys)
        if keys:
            _require(sum(item[k] for k in keys[:3]) == scored and item["choice_dates"] + scored <= row["orders"]
                     and item["missed_winners"] <= row["winners"], "Invalid cash ranking choices")
        _require(set(item) == {*keys, "within_date_auc", "bounds"}, "Unexpected cash ranking statistics")
        auc, bounds = item["within_date_auc"], item["bounds"]
        lower = 0 if keys else -1
        _require((type(auc) is float and lower <= auc <= 1) if mixed else auc is None, "Invalid cash ranking AUC")
        _require((type(bounds) is list and len(bounds) == 2 and all(type(x) is float for x in bounds)
                  and lower <= bounds[0] <= bounds[1] <= 1) if possible else bounds is None,
                 "Invalid cash ranking bounds")
        if mixed and not unknown:
            _require(bounds == [auc, auc], "Unexpected uncertainty on known cash rankings")
    check_first_choices(row, challenger)
    if mixed:
        gap = row[challenger]["within_date_auc"] - row["direct"]["within_date_auc"]
        _require(abs(gap - row["difference"]["within_date_auc"]) < 1e-15, "Inconsistent cash ranking difference")
    return row
