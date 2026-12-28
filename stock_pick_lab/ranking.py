"""Compare two archived orderings on the same dated opportunities."""

import re
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from itertools import combinations, groupby
from math import comb
from pathlib import Path
from statistics import fmean

from .data import _identity
from .paired_orders import PairedOrders
from .validation import _date, _digest, _encode, _read, paired_uncertainty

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


def _net(row, multiple):
    return row["proceeds"] - row["outlay"] - multiple * row["cost"]


def _day(rows, multiple):
    lots = [r for r in rows if r["state"] in ("completed", "unresolved")]
    settled = [r for r in lots if r["state"] == "completed"]
    amounts = {r["ticker"]: _net(r, multiple) for r in settled}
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


def _choices(rows):
    # Freeze both shortlists on the full submitted pool, even on pending dates.
    def choose(field):
        return [r["ticker"] for r in sorted(rows, key=lambda r: (r[field], r["ticker"]))[:3]]

    return choose("control_rank"), choose("rank")


def _sale(row, multiple):
    if row["state"] == "completed":
        return {"status": "completed", "net": Fraction(_net(row, multiple)), "principal": Fraction(row["outlay"]),
                "charges": Fraction(multiple * row["cost"])}
    # Both pending and overdue proceeds are unknown to the cash arithmetic.
    # Keep the number pending separately for each list depth.
    return {"status": "unfilled" if row["state"] == "unfilled" else "unresolved", "net": None, "principal": None}


def _comparison(pair, pending):
    result = pair.report()["overall"]
    for side, label in (("price", "control"), ("order", "model")):
        result[f"{label}_only_complete"] = result.pop(f"{side}_only_complete")
        for part, count in ((result, pending), (result["paired_sales"], 0)):
            arm = part[label] = part.pop(side)
            arm["pending"] = count
            arm["unresolved"] -= count
    return result


def _scores(days, choices, multiple, stocks):
    counts, scores = Counter(), []
    paired, reference = [], []
    required = [0.0, 0.0]
    optional = [Counter(), Counter()]
    selections = {depth: PairedOrders(basis="archive") for depth in (1, 3)} if stocks else {}
    pending = Counter()
    pool_returns, pool_wins = [], []
    for rows, (control, model) in zip(days, choices, strict=True):
        selected = set(control) | set(model)
        sales = {r["ticker"]: _sale(r, multiple) for r in rows if r["ticker"] in selected}
        signal = date.fromisoformat(rows[0]["date"])
        for depth, pair in selections.items():
            left, right = control[:depth], model[:depth]
            if rows[0]["state"] == "pending":
                pending[depth] += len(left)
            pair.add(signal, left, right, {key: sales[key] for key in set(left) | set(right)})
        totals, metrics, extremes = _day(rows, multiple)
        counts.update(totals)
        if totals["completed"] == len(rows):
            pool_returns.append(sum(Fraction(_net(r, multiple), r["outlay"]) for r in rows) / len(rows))
            pool_wins.append(Fraction(totals["wins"], len(rows)))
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
    full_pool = bool(days) and len(days) == len(pool_returns)
    return {
        "pool": {"dates": len(days), "complete_dates": len(pool_returns),
                 "mean_return_pct": float(100 * sum(pool_returns) / len(days)) if full_pool else None,
                 "mean_win_pct": float(100 * sum(pool_wins) / len(days)) if full_pool else None},
        **{f"top_{n}": _comparison(selections[n], pending[n]) if stocks else None for n in (1, 3)},
        **{k: counts[k] for k in ("completed", "wins", "comparable_pairs", "missing_pairs",
                                   "return_ties", "rank_ties", "control_rank_ties")},
        **{k: fmean(s[k] for s in scores) if scores else None
           for k in ("ordering", "control_ordering", "direction", "control_direction")},
        "scored_dates": len(scores),
        "difference_bounds": [-lower / 2, upper / 2] if lower is not None else None,
        "uncertainty": paired_uncertainty(paired, reference),
    }


def _summary(days, stocks):
    # Choose before filtering outcomes. Stable listing order resolves first-place ties.
    choices = [_choices(rows) for rows in days]
    first = [next(r for r in rows if r["ticker"] == model[0]) for rows, (_, model) in zip(days, choices)]
    issuers = Counter(r["issuer"] for r in first)
    states = Counter(r["state"] for rows in days for r in rows)
    top_states = Counter(r["state"] for r in first)
    return {
        "dates": len(days), "first": days[0][0]["date"] if days else None,
        "last": days[-1][0]["date"] if days else None,
        **{k: states[k] for k in _STATES},
        "top": {
            **{k: top_states[k] for k in _STATES},
            "changed_vs_control": sum(a[0] != b[0] for a, b in choices),
            "unique_issuers": len(issuers),
            "repeated_issuers": sum(count > 1 for count in issuers.values()),
            "largest_share": max(issuers.values()) / len(days) if days else None,
        },
        "base": _scores(days, choices, 1, stocks), "double": _scores(days, choices, 2, stocks),
    }


def review_ranking(path: Path) -> dict:
    """Read one bounded JSON manifest of eligible decisions and later settlements."""
    trial = _read(path)
    days = _groups(trial)
    trial["rows"] = [row for rows in days for row in rows]
    # Exclude the observation cutoff, receipts and amounts. A later review
    # can check that its original decision table is still intact.
    decisions = [[r[k] for k in ("date", "maturity", "ticker", "issuer", "rank", "control_rank", "up", "control_up")]
                 for r in trial["rows"]]
    scope = {k: v for k, v in trial.items() if k not in ("as_of", "rows")}
    stocks = trial["exchange"] != "INDEX"
    return {
        **{key: value for key, value in trial.items() if key != "rows"},
        "selection_id": _digest(["archived-ranks-v1", scope, decisions]),
        "input_id": _digest(trial), "status": "diagnostic_only", "source_verified": False,
        "verified_accuracy": False, "verified_forward": False, "trading_authority": False,
        "automatic_promotion": False, "overall": _summary(days, stocks),
        "years": {year: _summary(list(group), stocks) for year, group in
                  groupby(days, key=lambda rows: rows[0]["date"][:4])},
        "limitations": [
            "Ordering measures relative after-cost returns. Direction uses gross changes.",
            "Pairs share observations. Missing-pair bounds allow independent adverse assignments.",
            "Up to three stocks per list. Model minus control uses the same dates and submitted minor units.",
            "Pool averages require all eligible sales. Paired sales alone can be a biased subset.",
            "Observed sales include confirmed lots on incomplete dates. Pending and overdue lots widen win bounds.",
            "Gross cash may include distributions. Archived amounts cannot establish a sale-price rise.",
            "Missing cash must exceed its signed floor to turn positive. Win gap bounds count sales, not rates.",
            "Return intervals use fractional units on observed dates only. Schedules and pool coverage are unverified.",
            *([] if stocks else ["Stock selection comparisons are unavailable for index rankings."]),
            "External dates and ranks are unverified. No training, portfolio or execution claim.",
        ],
    }


def write_ranking_demo(output: Path, market: str) -> dict:
    """A small fictional decision archive with fixed ranks, costs and outcomes."""
    from .demo import _PROFILES, _TERMS
    from .study import _outside_forecast_book

    if market not in _PROFILES:
        raise ValueError("Unknown fictional market")
    venue, fee = _PROFILES[market][0], _TERMS[market][-1]
    rows = []
    for day, end, baseline, gains in (
        ("2024-12-02", "2024-12-09", (2, 1, 4, 3), (170, 290, 25, -400)),
        ("2025-02-03", "2025-02-10", (2, 1, 3, 4), (20, 90, -120, -250)),
        ("2025-03-03", "2025-03-10", (1, 4, 3, 2), (130, -40, 90, -60)),
    ):
        for rank, (other, gain) in enumerate(zip(baseline, gains, strict=True), 1):
            rows.append({"date": day, "maturity": end, "known": end, "state": "completed",
                         "ticker": f"{venue}:SPL{rank:02d}", "issuer": f"demo-{rank}",
                         "rank": rank, "control_rank": other, "up": rank < 3, "control_up": other < 3,
                         "outlay": 10000, "proceeds": 10000 + gain, "cost": fee})
    manifest = {"format": 1, "kind": "synthetic", "policy": "fictional-five", "horizon_sessions": 5,
                "model": "example-model", "control": "example-control", "exchange": venue,
                "as_of": rows[-1]["maturity"], "rows": rows}
    _outside_forecast_book(output)
    with Path(output).open("xb") as stream:
        stream.write(_encode(manifest) + b"\n")
    return {"synthetic": True, "exchange": venue, "rows": len(rows), "manifest": str(output)}
