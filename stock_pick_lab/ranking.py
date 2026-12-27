"""Compare two archived orderings on the same dated opportunities."""

import re
from collections import Counter, defaultdict
from itertools import combinations, groupby
from math import comb
from pathlib import Path
from statistics import fmean

from .data import _identity
from .validation import _date, _digest, _read, paired_uncertainty

_HEADER = {"format", "exchange", "kind", "policy", "model", "control", "horizon_sessions",
           "as_of", "rows"}
_FIELDS = {"date", "ticker", "issuer", "rank", "control_rank", "up", "control_up",
           "maturity", "state", "known", "outlay", "proceeds", "cost"}
_STATES = ("completed", "unresolved", "unfilled", "pending")


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value):
        raise ValueError("Invalid ranking identifier")


def _integer(value, minimum):
    if type(value) is not int or not minimum <= value <= 10**18:
        raise ValueError("Invalid integer amount or rank")


def _validate(row, venue, cutoff):
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise ValueError("Invalid ranked observation fields")
    _id(row["issuer"])
    key = row["ticker"]
    if not isinstance(key, str) or key.count(":") != 1:
        raise ValueError("Expected EXCHANGE:SYMBOL")
    exchange, symbol = _identity(*key.split(":"))
    if exchange != venue or key != f"{venue}:{symbol}":
        raise ValueError("Inconsistent ranking venue or ticker")
    for rank in ("rank", "control_rank"):
        _integer(row[rank], 1)
    if type(row["up"]) is not bool or type(row["control_up"]) is not bool:
        raise ValueError("Both direction calls must be booleans")
    decision, maturity = _date(row["date"]), _date(row["maturity"])
    state = row["state"]
    if (decision > cutoff or maturity <= decision or state not in _STATES
            or (state == "pending") != (maturity > cutoff)):
        raise ValueError("Inconsistent maturity or decision cutoff")
    if state in ("completed", "unfilled"):
        if not decision < _date(row["known"]) <= cutoff:
            raise ValueError("Invalid receipt date")
    elif row["known"] is not None:
        raise ValueError("Pending and unresolved receipts must remain null")
    if state == "completed":
        _integer(row["outlay"], 1)
        _integer(row["proceeds"], 0)
        _integer(row["cost"], 0)
    elif any(row[k] is not None for k in ("outlay", "proceeds", "cost")):
        raise ValueError("Amounts require completed outcomes")


def _groups(trial):
    if (not isinstance(trial, dict) or set(trial) != _HEADER or type(trial["format"]) is not int
            or trial["format"] != 1 or trial["kind"] not in ("synthetic", "historical", "paper", "forward")
            or not isinstance(trial["rows"], list)):
        raise ValueError("Invalid ranking manifest")
    for field in ("model", "control", "policy"):
        _id(trial[field])
    _integer(trial["horizon_sessions"], 1)
    cutoff, venue = _date(trial["as_of"]), trial["exchange"]
    if not isinstance(venue, str) or _identity(venue, "A")[0] != venue:
        raise ValueError("Expected a single uppercase exchange")
    groups = defaultdict(list)
    for row in trial["rows"]:
        _validate(row, venue, cutoff)
        groups[row["date"]].append(row)
    if len(groups) > 10_000 or sum(comb(len(rows), 2) for rows in groups.values()) > 1_000_000:
        raise ValueError("Review exceeds 10000 dates or 1000000 within-date pairs")
    for rows in groups.values():
        if len({r["maturity"] for r in rows}) != 1:
            raise ValueError("Maturity must match for all rows on a date")
        if any(len({r[key] for r in rows}) != len(rows) for key in ("ticker", "issuer")):
            raise ValueError("Duplicate ticker or issuer on a decision date")
        rows.sort(key=lambda r: r["ticker"])
    return [groups[day] for day in sorted(groups)]


def _upper(total, n, optional):
    """Maximize a mean when each extra value may be included or omitted."""
    for value, count in sorted(optional.items(), reverse=True):
        if n and value * n <= total:
            break
        total += value * count
        n += count
    return total / n if n else None


def _sign(x):
    return (x > 0) - (x < 0)


def _day(rows, multiple):
    lots = [r for r in rows if r["state"] in ("completed", "unresolved")]
    settled = [r for r in lots if r["state"] == "completed"]
    amounts = {r["ticker"]: r["proceeds"] - r["outlay"] - multiple * r["cost"] for r in settled}
    counts = Counter(completed=len(settled), wins=sum(p > 0 for p in amounts.values()))
    votes = control = 0
    optional = Counter()
    for a, b in combinations(lots, 2):
        rank = _sign(b["rank"] - a["rank"])
        other = _sign(b["control_rank"] - a["control_rank"])
        x, y = amounts.get(a["ticker"]), amounts.get(b["ticker"])
        if x is None or y is None:
            counts["missing_pairs"] += 1
            optional[abs(rank - other)] += 1
            continue
        # Compare fractions by integer cross-products, including exact economic ties.
        outcome = _sign(x * b["outlay"] - y * a["outlay"])
        if not outcome:
            counts["return_ties"] += 1
            continue
        counts["comparable_pairs"] += 1
        counts["rank_ties"] += not rank
        counts["control_rank_ties"] += not other
        votes += 1 + rank * outcome
        control += 1 + other * outcome

    n = counts["comparable_pairs"]
    metrics = None
    if n:
        metrics = {
            "ordering": votes / (2 * n), "control_ordering": control / (2 * n),
            "direction": fmean(r["up"] == (r["proceeds"] > r["outlay"]) for r in settled),
            "control_direction": fmean(r["control_up"] == (r["proceeds"] > r["outlay"]) for r in settled),
        }
    # A missing pair may move the two scores in opposite directions or tie
    # and leave the denominator. Evaluate each direction in half-vote units.
    extremes = [_upper(sign * (votes - control), n, optional) for sign in (-1, 1)]
    return counts, metrics, extremes


def _scores(days, multiple):
    counts, scores = Counter(), []
    paired, reference = [], []
    required = [0.0, 0.0]
    optional = [Counter(), Counter()]
    for rows in days:
        totals, metrics, extremes = _day(rows, multiple)
        counts.update(totals)
        if metrics:
            scores.append(metrics)
        if totals["missing_pairs"]:
            paired.append(None)
            reference.append(None)
        elif metrics:
            paired.append(metrics["ordering"])
            reference.append(metrics["control_ordering"])
        for i, value in enumerate(extremes):
            if metrics:
                required[i] += value
            elif value is not None:
                optional[i][value] += 1
    lower, upper = [_upper(required[i], len(scores), optional[i]) for i in (0, 1)]
    return {
        **{k: counts[k] for k in ("completed", "wins", "comparable_pairs", "missing_pairs",
                                   "return_ties", "rank_ties", "control_rank_ties")},
        **{k: fmean(s[k] for s in scores) if scores else None
           for k in ("ordering", "control_ordering", "direction", "control_direction")},
        "scored_dates": len(scores),
        "difference_bounds": [-lower / 2, upper / 2] if lower is not None else None,
        "uncertainty": paired_uncertainty(paired, reference),
    }


def _summary(days):
    # Choose before filtering outcomes. Stable listing order resolves first-place ties.
    first = [min(rows, key=lambda r: r["rank"]) for rows in days]
    controls = [min(rows, key=lambda r: r["control_rank"]) for rows in days]
    issuers = Counter(r["issuer"] for r in first)
    states = Counter(r["state"] for rows in days for r in rows)
    top_states = Counter(r["state"] for r in first)
    return {
        "dates": len(days), "first": days[0][0]["date"] if days else None,
        "last": days[-1][0]["date"] if days else None,
        **{k: states[k] for k in _STATES},
        "top": {
            **{k: top_states[k] for k in _STATES},
            "changed_vs_control": sum(a != b for a, b in zip(first, controls)),
            "unique_issuers": len(issuers),
            "repeated_issuers": sum(count > 1 for count in issuers.values()),
            "largest_share": max(issuers.values()) / len(days) if days else None,
        },
        "base": _scores(days, 1), "double": _scores(days, 2),
    }


def review_ranking(path: Path) -> dict:
    """Read one bounded JSON manifest of eligible decisions and later settlements."""
    trial = _read(path)
    days = _groups(trial)
    trial["rows"] = [row for rows in days for row in rows]
    return {
        **{key: value for key, value in trial.items() if key != "rows"},
        "input_id": _digest(trial), "status": "diagnostic_only", "source_verified": False,
        "automatic_promotion": False, "overall": _summary(days),
        "years": {year: _summary(list(group)) for year, group in
                  groupby(days, key=lambda rows: rows[0]["date"][:4])},
        "limitations": [
            "Ordering measures relative after-cost returns. Direction uses gross changes.",
            "Pairs share observations. Missing-pair bounds allow independent adverse assignments.",
            "External dates and ranks are unverified. No training, portfolio or execution claim.",
        ],
    }
