"""Compare two frozen corrections on common independent historical sales."""

from collections import Counter
from datetime import date
from decimal import localcontext

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import _prediction
from .horizon_metrics import _estimate, _probability, _ratio
from .horizon_walk import _Decision
from .peer_metrics import _Calls, _disposition

_COSTS = ("normal", "doubled")
_TARGETS = ("sale_rise", "profit")
_MODELS = ("prior", "frozen", "earlier", "refit")
_STATES = ("adjusted", "insufficient_history", "warmup_year", "abstained")
_STATUSES = ("completed", "unresolved", "skipped", "unfilled")
_SUPPORT = ("both", "earlier_only", "refit_only", "neither")


def _paired(day, forecast, earlier, refit):
    _require(type(day) is date and isinstance(forecast, dict) and all(
        isinstance(fit, _Decision) and fit.day == day and fit.status in _STATES
        and (fit.through is None or type(fit.through) is date and fit.through < day)
        for fit in (earlier, refit)), "Expected two projections from the same signal with only earlier labels")
    _require(earlier.feature == refit.feature, "Changed original ranking score")
    if forecast.get("judgment") == "abstained":
        _require(all(fit.models is None and fit.status == "abstained" for fit in (earlier, refit)),
                 "Changed forecast abstention")
        return None
    prior = tuple(_probability(forecast.get(k + "_prior")) for k in _TARGETS)
    frozen = tuple(_estimate(forecast, k) for k in _TARGETS)
    estimates = {"prior": prior, "frozen": frozen}
    for name, fit in (("earlier", earlier), ("refit", refit)):
        models = fit.models
        _require(fit.status != "abstained" and isinstance(models, dict)
                 and _prediction(models.get("original"))[1:3] == frozen
                 and _prediction(models.get("prior"))[1:3] == prior,
                 "Different frozen forecasts or priors")
        estimates[name] = _prediction(models.get("score"))[1:3]
        _require(fit.status == "adjusted" or models["score"] == models["original"],
                 "Unsupported correction must retain the frozen forecast")
    return estimates


def _sensitivity(total, n, unknown):
    """Each uncertain sale can add no grade, a negative grade or a positive grade.

    For exactly k more sales, the k smallest individual minima attain the
    lower endpoint. Use the k largest maxima for the upper endpoint. Search
    all k with a nonempty denominator, including zero for an observed sample.
    """
    def endpoint(upper):
        numerator = best = total
        count = n
        values = sorted((row[int(upper)] for row in unknown), reverse=upper)
        for size, change in enumerate(values, n + 1):
            numerator += change
            difference = numerator * count - best * size
            if not count or (difference > 0 if upper else difference < 0):
                best, count = numerator, size
        return _ratio(best, count)

    return {"observed": _ratio(total, n), "lower": endpoint(False), "upper": endpoint(True)}


class _Sample:
    def __init__(self):
        self.raw, self.eligible, self.support = Counter(), Counter(), Counter()
        self.wins = self.rises = 0
        self.models = {name: {key: _Calls() for key in _TARGETS} for name in _MODELS}
        self.unknown = {key: [] for key in _TARGETS}

    def add(self, projections, support, status, outcome):
        self.raw[status] += 1
        if projections is None:
            return
        self.eligible[status] += 1
        if status == "unresolved":
            for i, key in enumerate(_TARGETS):
                a, b = projections["earlier"][i], projections["refit"][i]
                changes = ((b - a) * (b + a), (b - a) * (b + a - 2))
                self.unknown[key].append((min(changes), max(changes)))
        if status != "completed":
            return
        self.support[support] += 1
        gross, _, net = outcome
        self.rises += gross > 0
        self.wins += net > 0
        for name, (rise, profit) in projections.items():
            self.models[name]["sale_rise"].add(rise, gross > 0)
            self.models[name]["profit"].add(profit, net > 0)

    def report(self):
        n = self.eligible["completed"]
        paired = {}
        for key, unknown in self.unknown.items():
            change = self.models["refit"][key].squared - self.models["earlier"][key].squared
            paired[key] = _sensitivity(change, n, unknown)
        return {
            "raw_statuses": {k: self.raw[k] for k in _STATUSES},
            "abstained": self.raw.total() - self.eligible.total(),
            "completed_without_model": self.raw["completed"] - n,
            **{k: self.eligible[k] for k in _STATUSES},
            "wins": self.wins, "sale_rises": self.rises,
            "support": {k: self.support[k] for k in _SUPPORT},
            "models": {name: {k: calls.report(n) for k, calls in targets.items()}
                       for name, targets in self.models.items()},
            "refit_minus_earlier": paired,
        }


class _Cost:
    def __init__(self):
        self.original, self.expanded = _Sample(), _Sample()
        self.interrupted = {status: Counter() for status in _STATUSES}
        self.stages = {"before_entry": 0, "holding": 0}

    def add(self, projections, support, complete, status, outcome, reason, entered):
        if complete:
            self.original.add(projections, support, status, outcome)
        else:
            self.interrupted[status][reason] += 1
            if status == "unresolved":
                self.stages["holding" if entered else "before_entry"] += 1
        self.expanded.add(projections, support, status, outcome)

    def report(self):
        return {
            "original": self.original.report(), "expanded": self.expanded.report(),
            "interrupted": {"statuses": {k: values.total() for k, values in self.interrupted.items()},
                            "unresolved_by_stage": dict(self.stages),
                            "reasons": {k: dict(values) for k, values in self.interrupted.items()}},
        }


class _Period:
    def __init__(self):
        self.mature = self.interrupted = self.abstained = 0
        self.states = {"earlier": Counter(), "refit": Counter()}
        self.costs = {k: _Cost() for k in _COSTS}

    def add(self, projections, earlier, refit, complete, results):
        self.mature += 1
        self.interrupted += not complete
        self.abstained += projections is None
        self.states["earlier"][earlier] += 1
        self.states["refit"][refit] += 1
        support = ("both" if refit == earlier == "adjusted" else "earlier_only" if earlier == "adjusted"
                   else "refit_only" if refit == "adjusted" else "neither")
        for cost, result in results.items():
            self.costs[cost].add(projections, support, complete, *result)

    def report(self):
        return {"mature": self.mature, "interrupted": self.interrupted, "abstained": self.abstained,
                "states": {name: {k: counts[k] for k in _STATES} for name, counts in self.states.items()},
                **{k: v.report() for k, v in self.costs.items()}}


class RecoveryMetrics:
    """Grade the original and expanded denominators without refitting either model."""

    def __init__(self):
        self._all = _Period()
        self._years = {}

    @research_arithmetic()
    def add(self, day, forecast, earlier, expanded, original, interrupted):
        """Use only the prefix simulation when the original window was interrupted."""
        projections = _paired(day, forecast, earlier, expanded)
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing coverage")
        complete = original["coverage"]["complete"]
        _require(interrupted is None if complete else isinstance(interrupted, dict),
                 "Supply separate prefix results exactly for interrupted paths")
        source = original if complete else interrupted
        results = {}
        for cost in _COSTS:
            status, outcome = _disposition(source.get(cost))
            reason = source[cost].get("reason", "unspecified")
            _require(type(reason) is str and reason, "Invalid disposition reason")
            results[cost] = status, outcome, reason, source[cost].get("entry") is not None
        year = str(day.year)
        if year not in self._years:
            self._years[year] = _Period()
        # Preserve squared differences between exact predictions with up to
        # 1300 decimal places, even if displayed probabilities round to a tie.
        with localcontext(prec=3300):
            for group in (self._all, self._years[year]):
                group.add(projections, earlier.status, expanded.status, complete, results)

    @research_arithmetic()
    def report(self) -> dict:
        with localcontext(prec=3300):
            return {"method": "matched-sale-recovery-v1", "automatic_promotion": False,
                    **self._all.report(), "by_signal_year": {k: v.report() for k, v in self._years.items()}}
