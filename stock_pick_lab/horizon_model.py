"""Evaluate externally frozen 15- and 90-session linear projections. No fitting."""

import re
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite
from sys import float_info

from .arithmetic import research_arithmetic
from .evidence import _day, _require
from .validation import _digest

_SESSIONS = {"swing": 15, "positional": 90}
_TARGETS = ("profit", "sale_rise", "gross")
_FIELDS = {
    "horizon_sessions", "model_id", "trained_through", "released_on",
    "completed", "distinct_dates", "cohort_span_days",
} | {target + suffix for target in _TARGETS for suffix in ("", "_prior", "_weight")}
_FEATURES = ("sma_200", "sma_50", "momentum_63_pct", "log_volatility_20_pct",
             "drawdown_from_63_high_pct", "volatility_adjusted_momentum")


def _finite(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _check(model, through):
    _require(type(model) is dict and model.keys() == _FIELDS, "Invalid horizon profile fields")
    sessions = model["horizon_sessions"]
    _require(type(sessions) is int and sessions in _SESSIONS.values(), "Expected 15 or 90 sessions")
    _require(type(model["model_id"]) is str and re.fullmatch("[0-9a-f]{64}", model["model_id"]),
             "Expected a lowercase SHA-256 model identifier")
    _require(type(model["trained_through"]) is str and type(model["released_on"]) is str,
             "Supply local training and release dates")
    trained = _day(model["trained_through"])
    _require(trained <= _day(model["released_on"]) <= through,
             "Training and release must finish in order by the base session")
    count, dates, span = model["completed"], model["distinct_dates"], model["cohort_span_days"]
    _require(all(type(n) is int for n in (count, dates, span)) and count >= 300
             and 120 <= dates <= min(count, span + 1) and 1095 <= span < trained.toordinal(),
             "Need at least 300 completed outcomes, 120 distinct dates and a 1095-day training span")
    for name in _TARGETS:
        coefficients = model[name]
        _require(type(coefficients) is list and len(coefficients) == 7 and all(map(_finite, coefficients)),
                 "Each projection requires one finite intercept and six finite coefficients")
        prior, weight = model[name + "_prior"], model[name + "_weight"]
        _require(_finite(prior) and (prior >= -1 if name == "gross" else 0 <= prior <= 1),
                 "Invalid training mean")
        _require(_finite(weight) and 0 <= weight <= 1, "Projection weights must be between zero and one")


def check_models(data: dict, through: date) -> dict:
    """Check the supplied claims at the last session before forecasting and detach the coefficients."""
    _require(type(through) is date and type(data) is dict and data.keys() == {"format", "models"}
             and type(data["format"]) is int and data["format"] == 1,
             "Supply version 1 models and a base session date")
    models = data["models"]
    _require(type(models) is dict and models.keys() == _SESSIONS.keys(), "Supply swing and positional models")
    checked = {}
    for name, sessions in _SESSIONS.items():
        model = models[name]
        _check(model, through)
        _require(model["horizon_sessions"] == sessions, "Wrong horizon for model name")
        checked[name] = {**model, **{key: model[key].copy() for key in _TARGETS}}
    _require(checked["swing"]["model_id"] != checked["positional"]["model_id"],
             "Use distinct model identifiers for each horizon")
    return {"format": 1, "models": checked}


def _measurements(row):
    if not isinstance(row, dict) or row.get("status") != "WATCH" or not isinstance(row.get("features"), dict):
        return None
    close = row.get("close")
    raw = {key: row["features"].get(key) for key in _FEATURES}
    if not _finite(close) or not all(map(_finite, raw.values())):
        return None
    slow, fast, momentum, volatility, drawdown, adjusted = raw.values()
    if min(close, slow, fast, volatility) <= 0:
        return None
    values = ((close / slow - 1) / .25, (close / fast - 1) / .10, momentum / 20,
              volatility / 2.5, drawdown / 10, adjusted / 2)
    if not all(map(isfinite, values)):
        return None
    # Pin the raw measurements, even when two distinct values clip to the same input.
    identifier = _digest({"close": close, **raw})
    return identifier, (Decimal(1), *(Decimal(str(max(-4., min(4., x)))) for x in values))


def _project(model, name, inputs):
    coefficients = (Decimal(str(value)) for value in model[name])
    raw = sum(x * coefficient for x, coefficient in zip(inputs, coefficients, strict=True))
    if name != "gross":
        raw = min(Decimal(1), max(Decimal(0), raw))
    weight = Decimal(str(model[name + "_weight"]))
    prior = Decimal(str(model[name + "_prior"]))
    result = weight * raw + (1 - weight) * prior
    _require(result >= -1 and isfinite(float(result)), "Expected a finite gross return no lower than -100%")
    return result


@research_arithmetic()
def estimate(model: dict, row: dict) -> dict:
    """Score one original WATCH row with a profile already checked against the study's base date."""
    _check(model, date.max)
    observed = _measurements(row)
    if observed is None:
        return {"feature_id": None, "profit_probability": None, "sale_rise_probability": None,
                "expected_gross": None, "judgment": "abstained"}
    feature_id, inputs = observed
    # Retain the intercept even when extreme terms cancel. A coefficient,
    # scaled feature and weight can each have 324 fractional decimal places.
    # Seven such terms with finite float coefficients need at most 311 integer digits.
    with localcontext(prec=1300):
        p, q, gross = (_project(model, name, inputs) for name in _TARGETS)
    prior = Decimal(str(model["profit_prior"]))
    if p > q:
        judgment = "profit_above_sale_rise"
    elif p <= prior:
        judgment = "at_prior" if p == prior else "below_prior"
    elif q < Decimal("0.5"):
        judgment = "below_half"
    else:
        judgment = "kept"
    return {"feature_id": feature_id, "profit_probability": float(p), "sale_rise_probability": float(q),
            "profit_probability_exact": format(p, "f"), "sale_rise_probability_exact": format(q, "f"),
            "expected_gross": float(gross), "judgment": judgment}
