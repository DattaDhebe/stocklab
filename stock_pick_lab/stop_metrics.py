"""Compare frozen probability pairs on exactly the same completed sales."""

from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from datetime import date
from math import log
from statistics import fmean

from .evidence import _require
from .shortlist import _UNITS_PER_ONE, _loss_units, _probability, _ratio
from .validation import paired_uncertainty

_MODELS = ("control", "with_stop", "prior")
_TARGETS = ("sale_rise", "profit")
_FIELDS = {name + "_probability" for name in _TARGETS}


class _Score:
    """Store only running counts and summed squared errors per signal date."""

    def __init__(self):
        self.correct = self.calls = self.hits = self.positives = 0
        self.squared = Counter()
        self.log_units = 0

    def add(self, day, p, actual):
        call = p >= .5
        self.correct += call == actual
        self.calls += call
        self.hits += call and actual
        self.positives += actual
        self.squared[day] += _loss_units(p, actual)
        # As for squared errors, accumulate rounded terms exactly in units
        # of the smallest positive float, independent of input order.
        loss = -log(max(1e-15, p if actual else 1 - p))
        numerator, denominator = loss.as_integer_ratio()
        self.log_units += numerator << (_UNITS_PER_ONE.bit_length() - denominator.bit_length())

    def report(self, n, counts):
        daily = (total / (_UNITS_PER_ONE * counts[d]) for d, total in self.squared.items())
        return {
            "scored": n, "correct": self.correct, "positive_calls": self.calls,
            "correct_positive_calls": self.hits, "precision": _ratio(self.hits, self.calls),
            "recall": _ratio(self.hits, self.positives), "accuracy": _ratio(self.correct, n),
            "brier": _ratio(sum(self.squared.values()), _UNITS_PER_ONE * n),
            "equal_date_brier": fmean(daily) if n else None,
            "log_loss": _ratio(self.log_units, _UNITS_PER_ONE * n),
        }


def _difference(control, alternative, days, counts, n, cache):
    # Difference before division avoids losing small changes between near-equal means.
    total = sum(alternative.values()) - sum(control.values())
    daily = tuple((alternative[d] - control[d]) / (_UNITS_PER_ONE * counts[d]) for d in days)
    if daily not in cache:
        cache[daily] = paired_uncertainty(daily, [0.] * len(days))
    paired = deepcopy(cache[daily])
    return {
        "brier": _ratio(total, _UNITS_PER_ONE * n),
        "equal_date_brier": paired["mean_excess"], "paired": paired,
    }


def _compare(models, days, counts, n, cache):
    result = {name: tally.report(n, counts) for name, tally in models.items()}
    contrasts = [("with_stop", "control")]
    if "recorded" in models:
        contrasts.extend([("control", "recorded"), ("with_stop", "recorded")])
    for new, old in contrasts:
        result[new + "_minus_" + old] = _difference(
            models[old].squared, models[new].squared, days, counts, n, cache)
    return result


def stop_scores(rows: Sequence, *, recorded=False) -> dict:
    """Compare matched (signal day, sale rose, net win, forecasts) records.

    A negative Brier difference favors the stop-aware model. Observed net wins
    without a higher sale price remain in both samples, including distributions.
    """
    _require(isinstance(rows, Sequence) and not isinstance(rows, (str, bytes, bytearray)),
             "Expected a sequence of completed sales")
    _require(type(recorded) is bool, "Expected a boolean control flag")
    models = (*_MODELS, "recorded") if recorded else _MODELS
    scores = {target: {model: _Score() for model in models} for target in _TARGETS}
    counts = Counter()
    exceptions = 0
    for row in rows:
        _require(isinstance(row, (tuple, list)) and len(row) == 4, "Invalid sale fields")
        day, rose, win, forecasts = row
        _require(type(day) is date and type(rose) is bool and type(win) is bool,
                 "Supply a signal date and two observed Boolean outcomes")
        _require(isinstance(forecasts, dict) and forecasts.keys() == set(models),
                 "Every sale requires the complete set of comparison forecasts")
        counts[day] += 1
        _require(len(counts) <= 10_000, "Expected at most 10000 signal dates")
        exceptions += win and not rose
        for model, pair in forecasts.items():
            _require(isinstance(pair, dict) and pair.keys() == _FIELDS, "Supply both forecast probabilities")
            q, p = pair["sale_rise_probability"], pair["profit_probability"]
            _probability(q)
            _probability(p)
            _require(model in ("prior", "recorded") or p <= q, "Model profit probability exceeds sale-rise probability")
            scores["sale_rise"][model].add(day, q, rose)
            scores["profit"][model].add(day, p, win)
    days = sorted(counts)
    n = counts.total()
    # The two targets can have identical paired errors. Bootstrap each distinct
    # series once per call, without sharing any result across studies.
    cache = {}
    return {
        "sales": n, "dates": len(days), "wins_without_rise": exceptions,
        **{target: _compare(models, days, counts, n, cache) for target, models in scores.items()},
    }
