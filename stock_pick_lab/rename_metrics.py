"""Pair frozen five-session direction forecasts before inspecting subsequent prices."""

from collections import Counter
from datetime import date
from itertools import groupby
from statistics import fmean

from .data import _identity
from .direction import _metrics
from .evidence import _label, _require
from .shortlist import _probability
from .validation import paired_uncertainty

_FIELDS = {"issuer", "rank", "probability", "prior", "normal", "doubled"}
_KNOWN = ("fall", "flat", "rise")
_STATES = (*_KNOWN, "unknown", "unfilled", "pending")


def _check_arm(rows, venue, priors, year):
    _require(type(rows) is dict, "Expected a frozen watchlist")
    issuers, ranks, availability = set(), {}, set()
    for ticker, row in rows.items():
        _require(type(ticker) is str and ticker.count(":") == 1, "Expected a qualified ticker")
        exchange, symbol = _identity(*ticker.split(":"))
        _require(exchange != "INDEX" and venue in (None, exchange) and ticker == f"{exchange}:{symbol}",
                 "Use one venue and canonical stock tickers")
        venue = exchange
        _require(type(row) is dict and row.keys() == _FIELDS and type(row["issuer"]) is str,
                 "Invalid watchlist observation")
        issuer = _label(row["issuer"])
        rank = row["rank"]
        _require(issuer not in issuers and type(rank) is int and 1 <= rank <= len(rows) and rank not in ranks,
                 "Expected one issuer per slot and consecutive watchlist ranks")
        issuers.add(issuer)
        ranks[rank] = ticker
        probability, prior = row["probability"], row["prior"]
        availability.add(probability is not None)
        if probability is not None:
            _probability(probability)
            if prior is not None:
                _probability(prior)
            _require(priors.setdefault(year, prior) == prior, "The frozen annual prior changed")
        else:
            _require(prior is None, "Prior without a model forecast")
        base, stress = row["normal"], row["doubled"]
        _require(base in _STATES and stress in _STATES and (base == "pending") == (stress == "pending"),
                 "Invalid five-session outcome")
        if stress in _KNOWN:
            _require(base in _KNOWN and _KNOWN.index(stress) <= _KNOWN.index(base),
                     "Higher entry slippage cannot improve or restore a direction")
    if True in availability:
        _require(len(availability) == 1, "Partial model coverage within a watchlist")
        order = sorted(rows, key=lambda key: (-rows[key]["probability"], key))
        _require(all(ranks[i] == ticker for i, ticker in enumerate(order, 1)), "Changed frozen model order")
    return venue, availability


def _check(trials):
    _require(type(trials) is list and len(trials) <= 10_000, "Expected up to 10000 dated comparisons")
    previous = venue = None
    original_priors, linked_priors = {}, {}
    for trial in trials:
        _require(type(trial) is tuple and len(trial) == 3, "Expected a date and two watchlists")
        day, original, linked = trial
        _require(type(day) is date and (previous is None or previous < day), "Expected increasing signal dates")
        previous = day
        venue, first = _check_arm(original, venue, original_priors, day.year)
        venue, second = _check_arm(linked, venue, linked_priors, day.year)
        _require(len(first | second) <= 1, "Compare two modeled watchlists or two unmodeled watchlists")
        for ticker in original.keys() & linked.keys():
            _require(all(original[ticker][k] == linked[ticker][k] for k in ("issuer", "normal", "doubled")),
                     "Inconsistent issuer or fifth-close outcome on a shared ticker")


def _group(rows, case):
    states = Counter(row[case] for row in rows)
    scored = [row for row in rows if row["probability"] is not None]
    model = None
    if scored:
        # Only mature unresolved forecasts widen accuracy bounds. Unfilled
        # openings, pending windows and absent forecasts have separate counts.
        known = [row for row in scored if row[case] in _KNOWN]
        pairs = [(row["probability"], row[case] == "rise") for row in known]
        unknown = sum(row[case] == "unknown" for row in scored)
        metrics = _metrics(pairs, unknown)
        model = {k: metrics[k] for k in ("known", "correct", "accuracy", "accuracy_bounds", "brier")}
        paired = [row for row in known if row["prior"] is not None]

        def loss(field):
            return fmean((r[field] - (r[case] == "rise"))**2 for r in paired) if paired else None

        model.update(unknown=unknown, half_brier=.25 if known else None, prior_known=len(paired),
                     matched_brier=loss("probability"), prior_brier=loss("prior"))
    return {"rows": len(rows), "known": sum(states[k] for k in _KNOWN), **{k: states[k] for k in _STATES},
            "missing_forecasts": len(rows) - len(scored), "model": model}


def _compare(trials, case):
    groups = {k: [] for k in ("original", "linked", "added", "displaced")}
    shared = {"original": [], "linked": []}
    losses = {"original": [], "linked": []}
    changed = reordered = 0
    for _, original, linked in trials:
        changed += original.keys() != linked.keys()
        common = sorted(original.keys() & linked.keys())
        reordered += any(original[k]["rank"] != linked[k]["rank"] for k in common)
        groups["displaced"].extend(row for k, row in original.items() if k not in linked)
        groups["added"].extend(row for k, row in linked.items() if k not in original)
        for name, rows in (("original", original), ("linked", linked)):
            groups[name].extend(rows.values())
            matches = [rows[k] for k in common]
            shared[name].extend(matches)
            errors = [(r["probability"] - (r[case] == "rise"))**2 for r in matches
                      if r["probability"] is not None and r[case] in _KNOWN]
            losses[name].append(fmean(errors) if errors else None)

    result = {name: _group(rows, case) for name, rows in groups.items()}
    matched = {name: _group(rows, case) for name, rows in shared.items()}
    # Keep every date, even days with no shared observation. A negative
    # linked-minus-original error means smaller squared error on that date.
    matched["paired_brier"] = (paired_uncertainty(losses["linked"], losses["original"])
                               if matched["original"]["model"] is not None else None)
    return {**result, "shared": matched, "changed_dates": changed, "rank_changed_dates": reordered,
            "known_change": result["added"]["known"] - result["displaced"]["known"]}


def _period(trials):
    def top(rows):
        return {ticker: row for ticker, row in rows.items() if row["rank"] <= 3}

    shortlists = [(day, top(a), top(b)) for day, a, b in trials]
    result = {"dates": len(trials)}
    for case, bps in (("normal", 5), ("doubled", 10)):
        result[case] = {"slippage_bps": bps, **_compare(trials, case), "top_three": _compare(shortlists, case)}
    return result


def _contrast(trials):
    result = _compare(trials, "normal")
    shared, added = result["shared"], result["added"]
    control, linked = shared["original"]["model"], shared["linked"]["model"]
    new = added["model"]
    paired = bool(control and linked and control["known"] and control["known"] == shared["original"]["known"])
    tested = bool(new and new["prior_known"] and new["prior_known"] == added["known"])
    return {"dates": len(trials), "known_change": result["known_change"],
            "shared_known": shared["original"]["known"], "added_known": added["known"],
            "displaced_known": result["displaced"]["known"],
            "lower_common_brier": linked["brier"] < control["brier"] if paired else None,
            "lower_added_brier": new["matched_brier"] < new["prior_brier"] if tested else None}


def _comparison(trials, years):
    """Preserve the first three calendar years and assess later evidence separately."""
    if not trials:
        return {"status": "insufficient_evidence"}
    first, last = trials[0][0].year, trials[-1][0].year
    primary = _contrast([t for t in trials if t[0].year < first + 3])
    later = _contrast([t for t in trials if t[0].year >= first + 3])
    checks = [part[k] for part in (primary, later) for k in ("lower_common_brier", "lower_added_brier")]
    annual = [year["normal"] for year in years.values()]
    covered = len(years) == last - first + 1 and all(
        year["shared"]["original"]["known"] and not year[arm]["missing_forecasts"]
        for year in annual for arm in ("linked", "original"))
    if not covered or None in checks:
        status = "insufficient_evidence"
    elif all(checks) and primary["known_change"] > 0:
        status = "research_only"
    else:
        status = "criteria_not_met"
    return {"status": status, "slippage_bps": 5, "first_year": first, "primary": primary, "later": later}


def summarize(trials):
    """Compare original and linked watchlists on identical dates, including empty screens."""
    _check(trials)
    years = {str(year): _period(list(group)) for year, group in groupby(trials, lambda t: t[0].year)}
    return {"automatic_promotion": False, "overall": _period(trials), "years": years,
            "comparison": _comparison(trials, years)}
