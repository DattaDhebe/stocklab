"""Review frozen conditional forecasts. No model fitting or live predictions."""

import hashlib
import json
import math
import os
import random
import re
import tempfile
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date
from fractions import Fraction
from pathlib import Path
from statistics import fmean, quantiles

from .arithmetic import checked_float
from .data import _identity
from .policy_payoffs import _bin, payoff_review
from .replay import _pct, _wilson

_STAGES = ("fit", "calibration", "policy", "outer_test", "holdout")
_MINIMUM = {"completed": 300, "distinct_dates": 120, "cohort_span_days": 1095}
_TRIAL = {"format", "trial", "model", "source", "policy", "exchange", "kind",
          "registered_on", "as_of", "starts", "horizon_sessions", "rows"}
_ROW = {"date", "ticker", "probability", "state", "end", "known", "net", "double_net"}
_LIMIT = 16_000_000
_FLAGS = {"probability_available": False, "automatic_promotion": False,
          "calibration_verified": False, "source_verified": False}


def _number(value):
    if type(value) not in (int, float) or not -1e100 <= value <= 1e100:
        raise ValueError("Expected a finite number within range")
    return value


def paired_uncertainty(picks: Sequence[float | None], baseline: Sequence[float | None]) -> dict:
    """One aligned pair per observed decision date, oldest first, in fractional units."""
    n = len(picks)
    if n != len(baseline) or n > 10_000:
        raise ValueError("Expected equal numbers of dates up to 10000")
    for series in (picks, baseline):
        for value in series:
            if value is not None:
                _number(value)
    pairs = [a - b for a, b in zip(picks, baseline) if a is not None and b is not None]
    reason = "missing_pair" if len(pairs) != n else "insufficient_dates" if n < 80 else None
    result = {"dates": n, "missing": n - len(pairs), "reason": reason,
              "mean_excess": fmean(pairs) if n and len(pairs) == n else None,
              "confidence": 0.95, "blocks": None}
    if reason:
        return result

    # Reuse the circular block sums across all draws. Truncate only the last block.
    blocks = []
    circular = pairs + pairs[:20]
    for length in (5, 10, 20):
        rng = random.Random(1729 + length)
        whole, extra = divmod(n, length)
        sums = [math.fsum(circular[i:i + length]) for i in range(n)]
        estimates = []
        for _ in range(300):
            total = math.fsum(sums[rng.randrange(n)] for _ in range(whole))
            if extra:
                i = rng.randrange(n)
                total += math.fsum(circular[i:i + extra])
            estimates.append(total / n)
        limits = quantiles(estimates, n=40, method="inclusive")
        blocks.append({"length": length, "replicates": 300,
                       "lower": limits[0], "upper": limits[-1]})
    return {**result, "blocks": blocks}


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected an exchange-local date YYYY-MM-DD")
    return value


def _bounds(trial):
    if not isinstance(trial, dict) or set(trial) != _TRIAL:
        raise ValueError("Invalid trial fields")
    for field, expected in (("format", 1), ("horizon_sessions", 5)):
        if type(trial[field]) is not int or trial[field] != expected:
            raise ValueError(f"Expected {field} = {expected}")
    for field in ("trial", "model", "source", "policy"):
        if not isinstance(trial[field], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", trial[field]):
            raise ValueError(f"Invalid {field} identifier")
    if trial["kind"] not in ("synthetic", "historical", "forward", "paper"):
        raise ValueError("Unknown evidence kind")
    venue = trial["exchange"]
    if not isinstance(venue, str) or _identity(venue, "A")[0] != venue:
        raise ValueError("Expected one uppercase exchange")
    if not isinstance(trial["rows"], list) or len(trial["rows"]) > 200_000:
        raise ValueError("Expected at most 200000 observations")
    if not isinstance(trial["starts"], dict) or set(trial["starts"]) != set(_STAGES):
        raise ValueError("Expected fit, calibration, policy, outer_test and holdout starts")
    starts = [_date(trial["starts"][stage]) for stage in _STAGES]
    cutoff = _date(trial["as_of"])
    registered = _date(trial["registered_on"])
    if registered > cutoff:
        raise ValueError("Trial registration is later than the review cutoff")
    if starts != sorted(set(starts)) or registered >= starts[3] or not starts[0] <= cutoff < starts[4]:
        raise ValueError("Invalid trial chronology or protected holdout")
    return starts


def _validate(row, trial, starts, *, unscored=False):
    if not isinstance(row, dict) or set(row) != _ROW:
        raise ValueError("Invalid observation fields")
    day = _date(row["date"])
    if not starts[0] <= day <= trial["as_of"]:
        raise ValueError("Decision outside the visible cohort")
    ticker = row["ticker"]
    if not isinstance(ticker, str) or ticker.count(":") != 1:
        raise ValueError("Expected EXCHANGE:SYMBOL")
    venue, symbol = _identity(*ticker.split(":"))
    if venue != trial["exchange"] or ticker != f"{venue}:{symbol}":
        raise ValueError("Use uppercase tickers from the declared exchange")
    if day >= starts[2] and not unscored:
        if not 0 <= _number(row["probability"]) <= 1:
            raise ValueError("Invalid frozen probability")
    elif row["probability"] is not None:
        raise ValueError("Fit and calibration rows cannot supply evaluated probabilities")
    if row["state"] == "unresolved":
        if row["end"] is not None or row["known"] is not None:
            raise ValueError("Unresolved outcomes require null dates")
    elif row["state"] in ("completed", "unfilled"):
        if not day < _date(row["end"]) <= _date(row["known"]) <= trial["as_of"]:
            raise ValueError("Invalid outcome or receipt chronology")
    else:
        raise ValueError("Unknown outcome state")
    if row["state"] == "completed":
        if Fraction(str(_number(row["double_net"]))) > Fraction(str(_number(row["net"]))):
            raise ValueError("Doubling costs on the same fill cannot increase its return")
    elif row["net"] is not None or row["double_net"] is not None:
        raise ValueError("Only completed fills can carry returns")


def _cohort(trial, *, unscored=False):
    starts = _bounds(trial)
    groups, seen = defaultdict(list), set()
    for row in trial["rows"]:
        _validate(row, trial, starts, unscored=unscored)
        key = (row["date"], row["ticker"])
        if key in seen:
            raise ValueError("Duplicate decision date and ticker")
        seen.add(key)
        groups[row["date"]].append(row)
    if len(groups) > 10_000:
        raise ValueError("Expected at most 10000 decision dates")
    stages = {name: [] for name in _STAGES[:-1]}
    purged = []
    for day in sorted(groups):
        i = bisect_right(starts, day) - 1
        members = groups[day]
        # Receipt cannot precede label end. A single overlap removes the entire date.
        if any(r["known"] and r["known"] >= starts[i + 1] for r in members):
            purged.append(day)
        else:
            stages[_STAGES[i]].extend(sorted(members, key=lambda r: r["ticker"]))
    return stages, purged


def _complete(rows):
    return [r for r in rows if r["state"] == "completed"]


def _weighted(rows, *, exact=False):
    """Each date with completed observations gets the same mass."""
    counts = Counter(r["date"] for r in rows)
    weights = {day: Fraction(1, len(counts) * n) if exact else 1 / (len(counts) * n)
               for day, n in counts.items()}
    return [(r, weights[r["date"]]) for r in rows]


def _fit_rate(complete):
    """Keep the normal-cost baseline exact through the classification cutoff."""
    counts = Counter(row["date"] for row in complete)
    wins = Counter(row["date"] for row in complete if row["net"] > 0)
    return sum(Fraction(wins[day], count) for day, count in counts.items()) / len(counts)


def _bins(rows, field):
    """Keep policy payoffs exact until after the outer forecasts have been classified."""
    groups = [[] for _ in range(5)]
    for row, weight in _weighted(rows, exact=True):
        groups[_bin(row)].append((row, weight))
    result = []
    for i, group in enumerate(groups):
        mass = sum(w for _, w in group)
        wins = sum(r[field] > 0 for r, _ in group)
        dates = len({r["date"] for r, _ in group})
        supported = len(group) >= 20 and dates >= 5 and min(wins, len(group) - wins) >= 5

        def payoff(won, group=group):
            members = [(r[field], w) for r, w in group if (r[field] > 0) == won]
            return sum(Fraction(str(x)) * w for x, w in members) / sum(w for _, w in members)

        result.append({
            "lower": i / 5, "upper": (i + 1) / 5, "completed": len(group), "dates": dates,
            "supported": supported,
            "mean_win": payoff(True) if supported else None,
            "mean_nonwin": payoff(False) if supported else None,
            "mean_probability": sum(Fraction(str(r["probability"])) * w for r, w in group) / mass if mass else None,
            "observed": sum(w for r, w in group if r[field] > 0) / mass if mass else None,
        })
    return result


def _classification(complete, field, constant, wins):
    """Count correctly classified sales, including correctly predicted non-wins."""
    n = len(complete)
    predictions = [r for r in complete if r["probability"] >= 0.5]
    true_wins = sum(r[field] > 0 for r in predictions)
    false_wins = len(predictions) - true_wins
    true_nonwins = n - wins - false_wins
    return {
        "threshold": 0.5, "predicted_wins": len(predictions),
        "true_wins": true_wins, "false_wins": false_wins,
        "missed_wins": wins - true_wins, "true_nonwins": true_nonwins,
        "accuracy_pct": _pct((true_wins + true_nonwins) / n),
        "fit_rate_accuracy_pct": _pct((wins if constant >= Fraction(1, 2) else n - wins) / n),
    }


def _outer(rows, policy, field, constant):
    complete = _complete(rows)
    baseline = {False: constant**2, True: (1 - constant)**2}
    dates = defaultdict(list)
    missing = {r["date"] for r in rows if r["state"] != "completed"}
    brier, losses = Fraction(), []
    for row, weight in _weighted(complete, exact=True):
        event, p = row[field] > 0, Fraction(str(row["probability"]))
        score = (p - event)**2
        brier += weight * score
        losses.append(-float(weight) * math.log(max(1e-15, p if event else 1 - p)))
        dates[row["date"]].append(score - baseline[event])
    deltas = [None if d in missing else sum(dates[d]) / len(dates[d]) for d in sorted(missing.union(dates))]
    # Resampling takes one floating-point difference per date. Compute the
    # observed comparison before rounding, including cancellation across dates.
    comparison = paired_uncertainty([float(d) if d is not None else None for d in deltas], [0] * len(deltas))
    if deltas and not missing:
        comparison["mean_excess"] = float(sum(deltas) / len(deltas))
    support = _bins(policy, field)
    payoffs = payoff_review(rows, field, support)
    bins = [{k: float(v) if isinstance(v, Fraction) else v for k, v in band.items()}
            for band in _bins(complete, field)]
    n = len(complete)
    wins = sum(r[field] > 0 for r in complete)
    return {
        "completed": n, "wins": wins, "hit_rate_pct": _pct(wins / n),
        "classification": _classification(complete, field, constant, wins),
        "hypothesis_pct": 80, "wilson_95_pct": _wilson(wins, n),
        "brier": float(brier), "log_loss": math.fsum(losses),
        "bins": bins, "vs_fit_rate": comparison,
        "policy_supported": payoffs["supported"], "positive_expectancy": payoffs["positive"],
        "policy_payoffs": payoffs,
    }


def _preflight(manifest, *, unscored=False):
    stages, purged = _cohort(manifest, unscored=unscored)
    retained = [r for rows in stages.values() for r in rows]
    completed = _complete(retained)
    dates = sorted({date.fromisoformat(r["date"]) for r in completed})
    support = {
        "submitted": len(manifest["rows"]), "retained": len(retained), "purged_dates": len(purged),
        "purged_rows": len(manifest["rows"]) - len(retained),
        "unresolved": sum(r["state"] == "unresolved" for r in manifest["rows"]),
        "unfilled": sum(r["state"] == "unfilled" for r in retained),
        "completed": len(completed), "distinct_dates": len(dates),
        "cohort_span_days": (dates[-1] - dates[0]).days if dates else None,
    }
    blockers = [key for key, floor in _MINIMUM.items() if (support[key] or 0) < floor]
    if support["unresolved"]:
        blockers.append("unresolved")
    partitions = {}
    for name, rows in stages.items():
        sample = _complete(rows)
        days = len({r["date"] for r in sample})
        partitions[name] = {"retained": len(rows), "completed": len(sample), "dates": days}
        size, breadth = {"fit": (20, 4), "calibration": (8, 2)}.get(name, (1, 1))
        if len(sample) < size or days < breadth:
            blockers.append(f"{name}_support")
        if name in ("fit", "calibration") and len({r["net"] > 0 for r in sample}) != 2:
            blockers.append(f"{name}_classes")
    if len(stages["fit"]) > 100_000:
        blockers.append("fit_capacity")
    return stages, purged, support, partitions, blockers


def review_trial(manifest: dict) -> dict:
    """Assess support after purging and score a fixed external forecast only."""
    stages, purged, support, partitions, blockers = _preflight(manifest)
    outer = None
    if not blockers:
        constant = _fit_rate(_complete(stages["fit"]))
        outer = {field: _outer(stages["outer_test"], _complete(stages["policy"]), field, constant)
                 for field in ("net", "double_net")}
        outer["fit_rate"] = float(constant)
        outer["fit_predicts_win"] = constant >= Fraction(1, 2)
    return {
        **_FLAGS, "status": "insufficient_evidence" if blockers else "diagnostic_only",
        **{k: manifest[k] for k in ("format", "trial", "model", "policy", "kind", "as_of",
                                    "horizon_sessions", "starts")},
        "exchange": manifest["exchange"], "minimum": dict(_MINIMUM), "support": support,
        "partitions": partitions, "purged": purged, "blockers": blockers, "outer": outer,
        "limitations": [
            "Declared inputs cannot prove original timing, complete coverage or independent calibration.",
            "Rates cover completed outer fills. Wilson intervals can be too narrow for correlated fills.",
            "Classification accuracy counts correct predictions of non-wins. Only net gains count as wins.",
            "The 80% hypothesis is unverified. No model approval or portfolio inference.",
        ],
    }


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(value):
    return hashlib.sha256(_encode(value)).hexdigest()


def _read(path, *, limit=None):
    if limit is None:
        limit = _LIMIT
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"Review file exceeds {limit // 1_000_000} MB")
    return _decode(raw)


def _decode(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return result

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_float=checked_float)
    except RecursionError:
        raise ValueError("Too many nested JSON fields") from None


def _pins(trial):
    starts = _bounds(trial)
    declaration = _digest({k: trial[k] for k in _TRIAL - {"as_of", "rows"}})
    pins = {}
    for row in trial["rows"]:
        _validate(row, trial, starts)
        key = _digest([row["date"], row["ticker"], row["probability"]])
        if key in pins:
            raise ValueError("Duplicate decision")
        pins[key] = None if row["state"] == "unresolved" else _digest(row)
    return declaration, pins


def _resume(trial, pins, saved):
    prior = _date(saved["as_of"])
    # An empty update can advance the checkpoint without adding a review.
    # Check the original review dates before reusing any saved scores.
    if not saved["history"] or any(
        not isinstance(review, dict) or not trial["registered_on"] <= _date(review.get("as_of")) <= prior
        for review in saved["history"]
    ):
        raise ValueError("Checkpoint review outside trial registration and cutoff")
    if trial["as_of"] < prior or not saved["pins"].keys() <= pins.keys():
        raise ValueError("Cutoff, decision or prediction history changed")
    matured = 0
    for row in trial["rows"]:
        key = _digest([row["date"], row["ticker"], row["probability"]])
        if key not in saved["pins"]:
            if row["date"] <= prior:
                raise ValueError("Cannot backfill an earlier decision")
        elif saved["pins"][key] != pins[key]:
            if saved["pins"][key] is not None or row["known"] <= prior:
                raise ValueError("Conflicting settlement or backdated receipt")
            matured += 1
    return matured


def _save(path, record):
    data = _encode({**record, "checksum": _digest(record)})
    if len(data) > _LIMIT:
        raise ValueError("Checkpoint exceeds 16 MB")
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


_SCORING = "policy-payoffs-v2"


def review_manifest(manifest: Path) -> dict:
    """Review a single local input without creating a checkpoint or returning its rows."""
    trial = _read(manifest)
    declaration, pins = _pins(trial)
    return {**review_trial(trial), "evidence_id": _digest([declaration, pins]), "scoring_version": _SCORING}


def review_file(manifest: Path, checkpoint: Path) -> dict:
    """Single-writer local review. Keep frozen decisions and all prior review summaries."""
    from .study import _outside_forecast_book

    _outside_forecast_book(checkpoint)
    trial = _read(manifest)
    declaration, pins = _pins(trial)
    evidence_id = _digest([declaration, pins])
    history, matured = [], 0
    lock = checkpoint.with_name(checkpoint.name + ".lock")
    with lock.open("x"):
        pass
    try:
        if checkpoint.is_symlink():
            raise ValueError("Expected a regular checkpoint")
        if checkpoint.exists():
            saved = _read(checkpoint)
            if (not isinstance(saved, dict)
                    or saved.pop("checksum", None) != _digest(saved)
                    or saved.get("declaration") != declaration
                    or not isinstance(saved.get("history"), list)
                    or not isinstance(saved.get("pins"), dict)
                    or not isinstance(saved.get("as_of"), str)):
                raise ValueError("Checkpoint or trial declaration changed")
            matured = _resume(trial, pins, saved)
            history = saved["history"]
            if saved.get("scoring_version", _SCORING) != _SCORING:
                raise ValueError("Unknown trial scoring version")
            # Older checkpoints used rounded expected returns. Recalculate
            # once on the same evidence, retaining the original score history.
            if pins == saved["pins"] and "scoring_version" in saved:
                # Advancing the cutoff closes empty dates even when no score changes.
                if trial["as_of"] > saved["as_of"]:
                    _save(checkpoint, {**saved, "as_of": trial["as_of"]})
                return {**_FLAGS, "status": "unchanged", "reused": True, "matured": 0,
                        "evidence_id": evidence_id, "scoring_version": _SCORING, "last_review": trial["as_of"]}
        report = review_trial(trial)
        scores = None
        if report["outer"]:
            scores = {field: {k: report["outer"][field][k] for k in
                              ("completed", "wins", "brier", "log_loss", "policy_supported", "positive_expectancy")}
                      for field in ("net", "double_net")}
        history.append({"evidence_id": evidence_id, "review_id": _digest(report), "scores": scores,
                        "scoring_version": _SCORING,
                        **{k: report[k] for k in ("as_of", "status", "blockers", "support")}})
        _save(checkpoint, {"declaration": declaration, "pins": pins,
                           "as_of": trial["as_of"], "history": history, "scoring_version": _SCORING})
        return {**report, "reused": False, "matured": matured, "evidence_id": evidence_id,
                "scoring_version": _SCORING}
    finally:
        lock.unlink()


def write_trial_demo(output: Path, market: str) -> dict:
    """Fictional two-week decision spacing with five weekday sessions to settlement."""
    from datetime import timedelta

    from .demo import _PROFILES
    from .study import _outside_forecast_book

    if market not in _PROFILES:
        raise ValueError("Unknown fictional market")
    venue = _PROFILES[market][0]

    def day(index, offset=0):
        return (date(2018, 1, 8) + timedelta(days=14 * index + offset)).isoformat()

    rows = []
    for i in range(180):
        for j, score in enumerate((0.8, 0.85, 0.9, 0.95, 0.55, 0.5)):
            # The policy-stage band at 0.8 breaks even at 0.8 for normal
            # fees and 0.9 for doubled fees. Outer outcomes vary separately.
            win = (i + j) % 2 == 0 if i < 100 else (7 * i + 3 * j) % 13 < 9
            rows.append({"date": day(i), "ticker": f"{venue}:SPL{j:02d}", "probability": score if i >= 75 else None,
                         "state": "completed", "end": day(i, 7), "known": day(i, 8),
                         "net": 0.02 if win else -0.08, "double_net": 0.01 if win else -0.09})
    trial = {"format": 1, "kind": "synthetic", "trial": "demo-v1", "policy": "fixed-five",
             "model": "fictional-score", "source": "weekday-example", "exchange": venue,
             "horizon_sessions": 5, "registered_on": day(-1), "as_of": day(179, 8),
             "starts": dict(zip(_STAGES, map(day, (0, 50, 75, 100, 180)), strict=True)), "rows": rows}
    _outside_forecast_book(output)
    with output.open("xb") as stream:
        stream.write(_encode(trial) + b"\n")
    return {"synthetic": True, "exchange": venue, "rows": len(rows), "manifest": str(output)}
