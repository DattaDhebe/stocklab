"""Exercise logistic regression and independent calibration on fictional candles only."""

import argparse
import json
from datetime import date, timedelta
from decimal import Decimal
from math import exp, fsum, sqrt
from random import Random

from .arithmetic import research_arithmetic
from .data import Bar
from .economics import HORIZON, POLICY, _fill, _size, _terms
from .research import Market
from .validation import _complete, _digest, _outer, _preflight, _weighted


def _fixture():
    """Generate weekdays through the last outcome, with no final holdout observations."""
    epoch = date(2018, 1, 1)
    starts = {"fit": 0, "calibration": 80, "policy": 116, "outer_test": 152, "holdout": 233}
    boundaries = {k: (epoch + timedelta(weeks=v)).isoformat() for k, v in starts.items()}
    days = [epoch + timedelta(days=7 * (i // 5) + i % 5) for i in range(-255, 1161)]
    rng = Random(128)
    candles = []
    for symbol in ("SPL_ONE", "SPL_TWO", "SPL_THREE", "SPL_FOUR"):
        price = 50
        for day in days:
            opening = price
            price = opening * (1.001 + rng.uniform(-0.011, 0.011))
            candles.append(Bar(day, "XSYN", symbol, opening, max(opening, price) * 1.002,
                               min(opening, price) * 0.998, price, 200_000))
    market = Market(candles, days[-1], selector="full")
    terms = [_terms(market, 20, 100_000, multiplier) for multiplier in (1, 2)]
    rows, features = [], {}
    for i in range(255, len(days) - HORIZON, HORIZON):
        decision = days[i]
        horizon = days[i + 1:i + 1 + HORIZON]
        for row in market.candidates(i):
            if row["status"] != "WATCH":
                continue
            close, data = row["close"], row["features"]
            key = decision.isoformat(), row["ticker"]
            features[key] = (close / data["sma_200"] - 1, data["sma_50"] / data["sma_200"] - 1,
                             data["atr_14"] / close)
            plan = _size(market, row, decision, terms[0], Decimal(10_000))
            normal = _fill(market, plan, decision, horizon, terms[0])
            # A sensitivity check reprices an identical purchase. Reapplying the
            # original cash budget at higher cost can silently change the lot.
            fixed = {k: v for k, v in plan.items() if k != "budget"}
            fixed["quantity"] = normal.quantity
            stress = _fill(market, fixed, decision, horizon, terms[1])
            if (normal.status != "completed" or stress.status != "completed"
                    or (stress.quantity, stress.reason, stress.day) != (normal.quantity, normal.reason, normal.day)):
                raise ValueError("Synthetic reference lot failed to settle")
            rows.append({"date": key[0], "ticker": key[1], "state": "completed",
                         "net": normal.net, "double_net": stress.net, "probability": None,
                         "end": normal.day.isoformat(), "known": horizon[-1].isoformat()})
    return {
        "format": 1, "trial": "self-check", "kind": "synthetic", "source": "weekday-fixture-1",
        "model": "logistic-1", "exchange": "XSYN", "policy": POLICY, "horizon_sessions": HORIZON,
        "registered_on": "2017-12-01", "starts": boundaries, "as_of": days[-1].isoformat(),
        "rows": rows,
    }, features


def _sigmoid(score):
    return 1 / (1 + exp(-score))


@research_arithmetic()
def run() -> dict:
    """No arguments, external data, persistent weights or serving interface."""
    trial, features = _fixture()
    if trial["kind"] != "synthetic":
        raise ValueError("Expected the built-in fictional cohort")
    stages, _, support, partitions, blockers = _preflight(trial, unscored=True)
    if blockers:
        raise ValueError(f"Insufficient support for the synthetic check: {blockers}")

    def inputs(row):
        return features[row["date"], row["ticker"]]

    def optimize(stage, transform, steps, penalty):
        # Standardize using only the assigned partition. Append a bias feature,
        # leaving its coefficient out of the L2 penalty.
        sample = _weighted(_complete(stages[stage]))
        columns = zip(*(transform(r) for r, _ in sample), strict=True)
        stats = []
        for column in columns:
            mu = fsum(x * w for x, (_, w) in zip(column, sample))
            sd = sqrt(fsum(w * (x - mu)**2 for x, (_, w) in zip(column, sample)))
            stats.append((mu, sd or 1.0))

        def design(row):
            return [max(-10, min(10, (x - m) / s))
                    for x, (m, s) in zip(transform(row), stats, strict=True)] + [1.0]

        points = [(design(r), int(r["net"] > 0), w) for r, w in sample]
        beta = [0.0] * (len(stats) + 1)

        def linear(vector):
            return fsum(x * b for x, b in zip(vector, beta))

        for _ in range(steps):
            gradient = [penalty * b for b in beta[:-1]] + [0.0]
            for vector, label, mass in points:
                error = mass * (_sigmoid(linear(vector)) - label)
                for j, x in enumerate(vector):
                    gradient[j] += error * x
            beta = [b - 0.05 * g for b, g in zip(beta, gradient)]
        return lambda r: linear(design(r))

    fitted = optimize("fit", inputs, 200, 0.1)
    calibrated = optimize("calibration", lambda r: [fitted(r)], 300, 0.01)
    trend = optimize("calibration", lambda r: [inputs(r)[0]], 300, 0.01)
    constant = fsum(w for r, w in _weighted(stages["fit"]) if r["net"] > 0)

    scores = {}
    forecasts = {"constant": lambda r: constant, "trend": lambda r: _sigmoid(trend(r)),
                 "logistic": lambda r: _sigmoid(calibrated(r))}
    for name, predict in forecasts.items():
        policy, outer = [[dict(row, probability=predict(row)) for row in stages[k]]
                         for k in ("policy", "outer_test")]
        scores[name] = {"forecast_id": _digest([r["probability"] for r in policy + outer])}
        for field in ("net", "double_net"):
            metrics = _outer(outer, policy, field, constant)
            scores[name][field] = {k: metrics[k] for k in
                                   ("completed", "brier", "log_loss", "policy_supported",
                                    "positive_expectancy", "bins")}
    return {
        "status": "synthetic_regression_only", "probability_available": False,
        "automatic_promotion": False, "holdout_loaded": False, "support": support,
        "partitions": partitions, "scores": scores,
        "notice": "Fictional software check only. No evidence about real stocks or trading outcomes.",
    }


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), allow_nan=False, indent=2))
