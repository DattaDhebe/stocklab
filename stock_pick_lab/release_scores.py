"""Compare unrounded historical forecasts in one scheduled release group."""

from datetime import date

from .evidence import _require
from .horizon_comparison import Comparison
from .horizon_walk import _Decision

_COSTS = ("normal", "doubled")
_TARGETS = ("sale_rise", "profit")
_PAIRED = ("sale_rise_brier_change", "profit_brier_change", "sale_rise_brier_bounds", "profit_brier_bounds")


def _compact(comparison):
    """Keep paired changes computed before rounding and their own denominators."""
    report = comparison.report()
    change = report["score_minus_original"]
    dates = report["by_date"]
    result = {k: change[k] for k in ("paired", "gross_mse_change_pp2", *_PAIRED)}
    result["dispositions"] = report["dispositions"]
    result["by_date"] = {k: dates[k] for k in ("dates", "scored_dates", "incomplete")}
    result["by_date"].update({k: dates["score_minus_original"][k] for k in _PAIRED})
    for source, label in (("original", "reference"), ("score", "score")):
        result[label] = {k + "_brier": report["models"][source][k]["brier"] for k in _TARGETS}
        result["by_date"][label] = {k + "_brier": dates[source][k + "_brier"] for k in _TARGETS}
    return result


class ReleaseScores:
    """Accumulate scores after the main walk has verified each original receipt."""

    def __init__(self):
        self._states = dict.fromkeys(("warmup_year", "insufficient_history", "adjusted", "abstained"), 0)
        self._paired = 0
        self._original = {cost: Comparison() for cost in _COSTS}
        self._january = {cost: Comparison() for cost in _COSTS}

    def observe(self, decision, original):
        _require(isinstance(decision, _Decision) and decision.status in self._states
                 and type(decision.day) is date and (decision.through is None
                 or type(decision.through) is date and decision.through < decision.day),
                 "Expected a projection trained before its signal date")
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
        complete = original["coverage"]["complete"]
        _require(not complete or all(isinstance(original.get(cost), dict) for cost in _COSTS),
                 "Expected original dispositions at both costs")
        if decision.status == "adjusted":
            # January support can be absent even when the rolling fit is ready.
            # Reuse the paired comparison with only the reference estimate changed.
            january = decision.year_start
            models = decision.models
            _require(isinstance(models, dict), "Missing adjusted forecast")
            frozen = dict(models, original=january) if january is not None else None
            for cost in _COSTS:
                sale = original[cost] if complete else None
                self._original[cost].observe(models, sale, signal=decision.day)
                if frozen is not None:
                    self._january[cost].observe(frozen, sale, signal=decision.day)
            self._paired += frozen is not None
        self._states[decision.status] += 1

    def report(self):
        result = {"mature_forecasts": dict(self._states), "year_start_offers": self._paired}
        for cost in _COSTS:
            result[cost] = {
                "score_minus_original": _compact(self._original[cost]),
                "score_minus_year_start": _compact(self._january[cost]),
            }
        return result
