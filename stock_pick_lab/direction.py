"""Audit archived forecasts of the fifth close. No fitting or trade simulation."""

from bisect import insort
from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import groupby
from pathlib import Path
from statistics import fmean

from .data import _identity
from .ranking import _id, _integer
from .shortlist import _direction_counts
from .validation import _date, _digest, _number, _read

_HEADER = {"format", "exchange", "model", "kind", "as_of", "sessions", "test_year", "rows"}
_FIELDS = {"date", "ticker", "issuer", "probability", "trend", "momentum", "close",
           "stop", "open", "open_ok", "closes", "known"}
_RANKS = {"model": "probability", "trend": "trend", "momentum": "momentum"}


def _check_row(row, sessions, positions, venue, year, cutoff):
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise ValueError("Invalid direction observation fields")
    day = _date(row["date"])
    if day not in positions:
        raise ValueError("Decision outside the declared sessions")
    _id(row["issuer"])
    key = row["ticker"]
    if not isinstance(key, str) or key.count(":") != 1:
        raise ValueError("Expected EXCHANGE:SYMBOL")
    exchange, symbol = _identity(*key.split(":"))
    if venue != exchange or key != f"{venue}:{symbol}":
        raise ValueError("Inconsistent exchange or ticker")
    if _number(row["trend"]) <= 0:
        raise ValueError("Expected positive trend distance")
    if row["momentum"] is not None:
        _number(row["momentum"])
    if row["probability"] is not None and (
            row["momentum"] is None or int(day[:4]) < year or not 0 <= _number(row["probability"]) <= 1):
        raise ValueError("Invalid forecast or forecast outside test scope")
    _integer(row["close"], 1)
    _integer(row["stop"], 1)
    if row["stop"] >= row["close"] or type(row["open_ok"]) is not bool:
        raise ValueError("Invalid stop or opening eligibility")
    index = positions[day]
    count = min(5, len(sessions) - index - 1)
    if row["open"] is not None:
        _integer(row["open"], 1)
        if not count:
            raise ValueError("Opening outside the cutoff")
    elif row["open_ok"]:
        raise ValueError("A missing opening cannot be eligible")
    if not isinstance(row["closes"], list) or len(row["closes"]) != count:
        raise ValueError("Expected one close or null for each available subsequent session")
    for price in row["closes"]:
        if price is not None:
            _integer(price, 1)
    if count == 5:
        if row["known"] is None and row["closes"][-1] is None:
            return
        if not sessions[index + 5] <= _date(row["known"]) <= cutoff:
            raise ValueError("Receipt must cover all five sessions through the cutoff")
    elif row["known"] is not None:
        raise ValueError("The five-session label is still pending")


def _cohorts(trial):
    if (not isinstance(trial, dict) or set(trial) != _HEADER or type(trial["format"]) is not int
            or trial["format"] != 1 or trial["kind"] not in ("historical", "synthetic", "forward")
            or not isinstance(trial["rows"], list)):
        raise ValueError("Invalid direction manifest")
    venue, cutoff, year = trial["exchange"], _date(trial["as_of"]), trial["test_year"]
    if not isinstance(venue, str) or _identity(venue, "A")[0] != venue:
        raise ValueError("Expected one uppercase exchange")
    _id(trial["model"])
    if type(year) is not int or not 1 <= year <= int(cutoff[:4]):
        raise ValueError("Invalid first test year")
    sessions = trial["sessions"]
    if (not isinstance(sessions, list) or not 1 <= len(sessions) <= 10000
            or sessions != sorted({_date(d) for d in sessions}) or sessions[-1] != cutoff):
        raise ValueError("Expected unique chronological sessions ending at the cutoff")
    positions = {d: i for i, d in enumerate(sessions)}
    for row in trial["rows"]:
        _check_row(row, sessions, positions, venue, year, cutoff)
    trial["rows"].sort(key=lambda r: (r["date"], r["ticker"]))
    result = []
    for day, group in groupby(trial["rows"], key=lambda r: r["date"]):
        rows = list(group)
        if any(len({r[key] for r in rows}) != len(rows) for key in ("issuer", "ticker")):
            raise ValueError("Duplicate issuer or ticker on one decision date")
        pool = [r for r in rows if r["momentum"] is not None]
        if len({r["probability"] is None for r in pool}) > 1:
            raise ValueError("Partial forecasts would change the comparison pool")
        result.append((int(day[:4]), pool, len(rows) - len(pool)))
    return result


def _outcome(row, bps):
    if len(row["closes"]) < 5:
        return "pending"
    opening, reference = row["open"], row["close"]
    # A refusal only explains the opening. It cannot establish that the
    # complete fifth-close path or its issuer was observable.
    if opening is None or row["known"] is None or None in row["closes"]:
        return "unknown"
    # One integer unit is a venue-specific tick. Round half a tick upward.
    entry = (opening * (10_000 + bps) + 5_000) // 10_000
    if (not row["open_ok"] or opening <= row["stop"]
            or any(200 * abs(x - reference) > reference for x in (opening, entry))):
        return "unfilled"
    terminal = row["closes"][-1]
    return "rise" if terminal > entry else "flat" if terminal == entry else "fall"


def _priors(cohorts, years):
    # A date enters the reference sample as one block only in the calendar
    # year following its last receipt. This also purges labels spanning January.
    releases = defaultdict(list)
    for _, rows, _ in cohorts:
        if not rows or any(r["known"] is None for r in rows):
            continue
        labels = [_outcome(r, 5) for r in rows]
        known = [label == "rise" for label in labels if label in ("rise", "fall", "flat")]
        if known:
            release_year = int(max(r["known"] for r in rows)[:4]) + 1
            releases[release_year].append((len(known), fmean(known)))
    history, result = [], {}
    labels = 0
    for year in sorted(set(releases).union(years)):
        for count, frequency in releases[year]:
            history.append(frequency)
            labels += count
        if year in years:
            rate = fmean(history) if labels >= 300 and len(history) >= 120 else None
            result[year] = {"dates": len(history), "observations": labels,
                            "rate": rate if rate and rate < 1 else None}
    return result


def _metrics(pairs, unknown):
    rises = tp = fp = 0
    for p, rose in pairs:
        rises += rose
        if p >= .5:
            tp += rose
            fp += not rose
    return {**_direction_counts(rises, len(pairs) - rises, tp, fp, unknown),
            "brier": fmean((p - y)**2 for p, y in pairs) if pairs else None}


def _evaluate(cohorts, priors, bps):
    states, exclusion, top = Counter(), Counter(), Counter()
    rates = {name: [] for name in (*_RANKS, "pool")}
    scores, baseline = [], []
    unavailable = abstained = slots = 0
    missing_prior = False
    for year, pool, removed in cohorts:
        unavailable += removed
        if not pool or pool[0]["probability"] is None:
            abstained += len(pool)
            exclusion["abstained"] += 1
            continue
        reserved = {name: [r["ticker"] for r in sorted(pool, key=lambda r: -r[field])[:3]]
                    for name, field in _RANKS.items()}
        slots += min(len(pool), 3)
        outcomes = {r["ticker"]: _outcome(r, bps) for r in pool}
        states.update(outcomes.values())
        known = {k: v == "rise" for k, v in outcomes.items() if v in ("rise", "flat", "fall")}
        prior = priors[year]["rate"]
        missing_prior |= prior is None
        for row in pool:
            if row["ticker"] in known:
                target = known[row["ticker"]]
                scores.append((row["probability"], target))
                if prior is not None:
                    baseline.append((prior, target))
        for name, keys in reserved.items():
            top[name] += sum(k in known for k in keys)
        if "pending" in outcomes.values():
            exclusion["pending"] += 1
        elif len(pool) < 3:
            exclusion["short_list"] += 1
        elif "unknown" in outcomes.values():
            exclusion["unknown"] += 1
        elif any(k not in known for keys in reserved.values() for k in keys):
            exclusion["missed"] += 1
        elif len(known) <= 3:
            exclusion["no_peer"] += 1
        else:
            exclusion["matched"] += 1
            rates["pool"].append(fmean(known.values()))
            for name, keys in reserved.items():
                rates[name].append(fmean(known[k] for k in keys))
    unknown = states["unknown"]
    return {
        "slippage_bps": bps, "unavailable": unavailable, "abstained": abstained,
        "known": len(scores), "unknown": unknown, "pending": states["pending"],
        "unfilled": states["unfilled"], "rises": states["rise"], "flat": states["flat"],
        "rise_rate": states["rise"] / len(scores) if scores else None,
        "model": _metrics(scores, unknown),
        "non_rise": {"probability": 0, **_metrics([(0, y) for _, y in scores], unknown)},
        "half": _metrics([(0.5, y) for _, y in scores], unknown),
        "prior": _metrics([], 0) if missing_prior else _metrics(baseline, unknown),
        "reserved_slots": slots, "top_known": {k: top[k] for k in _RANKS},
        "paired": {**{k: exclusion[k] for k in ("abstained", "pending", "short_list", "unknown",
                                                "missed", "no_peer", "matched")},
                   "rates": {k: fmean(v) if v else None for k, v in rates.items()}},
    }


class _ErrorHistory:
    """One mean per signal date. Late arrivals can affect later decisions only."""

    def __init__(self):
        self.days = []
        self.errors = defaultdict(list)

    def add(self, signal, error):
        if signal not in self.errors:
            insort(self.days, signal)
            if len(self.days) > 63:
                self.days.pop(0)
        self.errors[signal].append(error)

    def shift(self):
        if len(self.days) < 63:
            return None
        return 0.5 * fmean(fmean(self.errors[day]) for day in self.days)


def _corrections(test, priors):
    model, prior = _ErrorHistory(), _ErrorHistory()
    waiting, adjustments = [], {}
    for year, pool, _ in test:
        if not pool or pool[0]["probability"] is None:
            continue
        day = pool[0]["date"]
        while waiting and waiting[0][0] < day:
            _, signal, error, control_error = heappop(waiting)
            model.add(signal, error)
            if control_error is not None:
                prior.add(signal, control_error)
        adjustments[day] = model.shift(), prior.shift()
        rate = priors[year]["rate"]
        for row in pool:
            outcome = _outcome(row, 5)
            if outcome in ("rise", "fall", "flat"):
                target = int(outcome == "rise")
                heappush(waiting, (row["known"], day, target - row["probability"],
                                   target - rate if rate is not None else None))
    return adjustments


def _rescore(group, priors, shifts, bps):
    def adjust(p, shift):
        return p if shift is None else min(1.0, max(0.0, p + shift))

    # Preserve original forecasts and all reservations. Apply offsets only to
    # the diagnostic scores, including unadjusted observations during warm-up.
    original = _evaluate(group, priors, bps)
    scores, controls = [], []
    adjusted = adjusted_prior = available_dates = adjusted_dates = 0
    for year, pool, _ in group:
        if not pool or pool[0]["probability"] is None:
            continue
        offset, reference = shifts[pool[0]["date"]]
        available_dates += 1
        adjusted_dates += offset is not None
        rate = priors[year]["rate"]
        for row in pool:
            label = _outcome(row, bps)
            if label in ("rise", "fall", "flat"):
                scores.append((adjust(row["probability"], offset), label == "rise"))
                adjusted += offset is not None
                if rate is not None:
                    controls.append((adjust(rate, reference), label == "rise"))
                    adjusted_prior += reference is not None
    if len(scores) != original["known"]:
        raise ValueError("Direction review changed its original denominator")
    missing = original["unknown"]
    return {
        **{k: original[k] for k in ("model", "prior", "half", "non_rise", "known", "unknown", "unfilled", "pending")},
        "forecast_dates": available_dates, "adjusted_dates": adjusted_dates,
        "adjusted_known": adjusted, "prior_adjusted_known": adjusted_prior,
        "adjusted_model": _metrics(scores, missing),
        "adjusted_prior": (_metrics(controls, missing) if original["prior"]["brier"] is not None
                           else _metrics([], 0)),
    }


def _error_review(test, years, priors, start, cutoff):
    shifts = _corrections(test, priors)

    def summary(group):
        return {"base": _rescore(group, priors, shifts, 5),
                "stress": _rescore(group, priors, shifts, 10)}

    annual = {str(year): summary(group) for year, group in years.items()}
    primary = summary([c for c in test if c[0] < start + 3])
    base = primary["base"]
    comparisons = [annual[str(y)]["base"] for y in range(start, start + 3) if str(y) in annual]
    criteria = None
    status = "insufficient_evidence"
    if (int(cutoff[:4]) >= start + 3 and len(comparisons) == 3
            and all(r["known"] and not r["pending"] for r in comparisons)
            and base["adjusted_known"] and base["prior_adjusted_known"]
            and base["prior"]["brier"] is not None):
        criteria = {
            "lower_brier_than_all": all(base["adjusted_model"]["brier"] < base[k]["brier"]
                                        for k in ("model", "prior", "adjusted_prior", "half")),
            "lower_brier_in_two_years": sum(r["adjusted_model"]["brier"] < r["model"]["brier"]
                                            for r in comparisons) >= 2,
            "accuracy_preserved": base["adjusted_model"]["accuracy"] >= base["model"]["accuracy"],
        }
        status = "research_only" if all(criteria.values()) else "criteria_not_met"
    return {
        "status": status, "criteria": criteria, "window_dates": 63, "error_fraction": 0.5,
        "primary_years": list(range(start, start + 3)), "primary": primary, "years": annual,
        "notice": "Exploratory reuse of overlapping outcomes. Rankings and fills remain unchanged.",
    }


def review_direction(path: Path, *, recent_errors: bool = False) -> dict:
    """Check same-pool archived direction forecasts for one venue and horizon."""
    if type(recent_errors) is not bool:
        raise ValueError("Expected a boolean recent_errors flag")
    trial = _read(path)
    cohorts = _cohorts(trial)
    test = [c for c in cohorts if c[0] >= trial["test_year"]]
    years = defaultdict(list)
    for cohort in test:
        years[cohort[0]].append(cohort)
    priors = _priors(cohorts, years)

    def summarize(group):
        return {"dates": len(group), "base": _evaluate(group, priors, 5),
                "stress": _evaluate(group, priors, 10)}

    report = {
        **{k: v for k, v in trial.items() if k not in ("rows", "sessions")},
        "input_id": _digest(trial), "horizon_sessions": 5, "price_only": True,
        "probability_available": False, "source_verified": False, "automatic_promotion": False,
        "status": "diagnostic_only", "overall": summarize(test),
        "years": {str(y): {**summarize(group), "prior_support": priors[y]}
                  for y, group in years.items()},
        "limitations": [
            "The fifth close is independent of earlier exits. No fees, profits or funded fills.",
            "Declared sessions, issuer history, signal eligibility and forecast timing are unverified.",
            "A local report cannot establish forward performance or authorize model selection.",
        ],
    }
    if recent_errors:
        report["recent_errors"] = _error_review(test, years, priors, trial["test_year"], trial["as_of"])
    return report
