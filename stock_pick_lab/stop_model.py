"""Two fixed logistic comparisons for offline, completed-sale research only."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from math import exp, fsum, isfinite, log, log1p, sqrt
from operator import mul

_L2 = 25.0
_MAX_ROWS = 200_000
_MAX_STEPS = 60
_FAILURE = "Offline logistic fit did not converge"


@dataclass(frozen=True, slots=True, repr=False)
class _Stages:
    # Intercept first, then one slope per bounded input. No fitted scaling.
    sale: tuple[float, ...]
    conditional: tuple[float, ...]


@dataclass(frozen=True, slots=True, repr=False)
class _Pair:
    control: _Stages
    with_stop: _Stages


def _check_features(features):
    if (type(features) is not tuple or len(features) != 7
            or any(type(x) not in (int, float) or not -4 <= x <= 4 for x in features)
            or features[-1] < 0):
        raise ValueError("Expected six inputs in [-4, 4] and one stop distance in [0, 4]")


def _cohort(rows):
    if type(rows) not in (tuple, list) or len(rows) > _MAX_ROWS:
        raise ValueError("Expected a list or tuple of at most 200000 completed outcomes")
    dates = Counter()
    counts = dict.fromkeys(("no_rise", "rise_no_win", "rise_win", "win_without_rise"), 0)
    for row in rows:
        if type(row) is not tuple or len(row) != 4:
            raise ValueError("Expected a completed signal with seven features and two outcomes")
        day, features, rose, win = row
        if type(day) is not date or type(rose) is not bool or type(win) is not bool:
            raise ValueError("Expected a signal date, a sale rise flag and a net win flag")
        _check_features(features)
        dates[day] += 1
        if rose:
            counts["rise_win" if win else "rise_no_win"] += 1
        else:
            counts["win_without_rise" if win else "no_rise"] += 1
    span = (max(dates) - min(dates)).days if dates else 0
    reasons = {
        "insufficient_completed": len(rows) < 300, "insufficient_dates": len(dates) < 120,
        "insufficient_span": span < 1095, "missing_no_rise": not counts["no_rise"],
        "missing_rise_no_win": not counts["rise_no_win"], "missing_rise_win": not counts["rise_win"],
        "win_without_rise": counts["win_without_rise"] > 0,
    }
    return dates, {
        "completed": len(rows), "distinct_dates": len(dates), "cohort_span_days": span,
        "counts": counts, "blocked_by": [key for key, blocked in reasons.items() if blocked],
    }


def support(rows) -> dict:
    """Prior to fitting, check completed rows and the nested-outcome assumption."""
    return _cohort(rows)[1]


def _solve(hessian, gradient):
    """Cholesky solve using only the lower triangle of the positive definite Hessian."""
    n = len(gradient)
    step = gradient.copy()
    for j in range(n):
        for k in range(j + 1):
            value = hessian[j][k] - fsum(hessian[j][i] * hessian[k][i] for i in range(k))
            if not isfinite(value) or (j == k and value <= 0):
                raise ValueError(_FAILURE)
            hessian[j][k] = sqrt(value) if j == k else value / hessian[k][k]
        step[j] = (step[j] - fsum(hessian[j][i] * step[i] for i in range(j))) / hessian[j][j]
    for j in reversed(range(n)):
        step[j] = (step[j] - fsum(hessian[i][j] * step[i] for i in range(j + 1, n))) / hessian[j][j]
    if not all(map(isfinite, step)):
        raise ValueError(_FAILURE)
    return step


def _objective(points, beta):
    def contributions():
        for vector, outcome, mass in points:
            score = fsum(map(mul, vector, beta))
            adverse = -score if outcome else score
            yield mass * (max(adverse, 0.) + log1p(exp(-abs(score))))

    return fsum(contributions()) + _L2 / 2 * fsum(b * b for b in beta[1:])


def _step(points, beta):
    n = len(beta)
    gradient = [0.] + [_L2 * b for b in beta[1:]]
    hessian = [[0.] * i + [_L2 if i else 0.] for i in range(n)]
    for vector, outcome, mass in points:
        score = fsum(map(mul, vector, beta))
        # Keep both probability tails accurate without exponentiating a large positive score.
        tail = exp(-abs(score))
        scaled = mass / (1 + tail)
        if outcome:
            error = -scaled * (tail if score >= 0 else 1)
        else:
            error = scaled * (1 if score >= 0 else tail)
        curvature = scaled * tail / (1 + tail)
        for j, x in enumerate(vector):
            gradient[j] += error * x
            row = hessian[j]
            factor = curvature * x
            for k in range(j + 1):
                row[k] += factor * vector[k]
    return gradient, _solve(hessian, gradient)


def _fit(points):
    positives = fsum(w for _, y, w in points if y)
    negatives = fsum(w for _, y, w in points if not y)
    beta = [log(positives / negatives)] + [0.] * (len(points[0][0]) - 1)
    value = _objective(points, beta)
    for _ in range(_MAX_STEPS):
        gradient, step = _step(points, beta)
        if max(map(abs, step)) <= 1e-10 and max(map(abs, gradient)) <= 1e-9 + 1e-12 * len(points):
            return tuple(beta)
        descent = fsum(map(mul, gradient, step))
        scale = 1.
        for _ in range(32):
            trial = [b - scale * delta for b, delta in zip(beta, step, strict=True)]
            updated = _objective(points, trial)
            if updated <= value - .0001 * scale * descent + 1e-14 * value:
                value, beta = updated, trial
                break
            scale *= .5
        else:
            break
    raise ValueError(_FAILURE)


def fit_pair(rows) -> _Pair:
    """Fit both comparisons on the same supplied training cohort. No fallback or tuning."""
    dates, review = _cohort(rows)
    if review["blocked_by"]:
        raise ValueError("Unsupported offline cohort. " + ", ".join(review["blocked_by"]))
    ordered = sorted(rows)

    def fit(width):
        # Both stages divide by ALL completions on the original decision date.
        # Restricting the second stage to rises must not upweight sparse dates.
        sale = _fit([((1., *v[:width]), rose, 1 / dates[d]) for d, v, rose, _ in ordered])
        win = _fit([((1., *v[:width]), won, 1 / dates[d]) for d, v, rose, won in ordered if rose])
        return _Stages(sale, win)

    return _Pair(fit(6), fit(7))


def predict_pair(model, features) -> dict:
    """Compute paired offline scores. The net-win event requires a higher sale."""
    _check_features(features)
    if type(model) is not _Pair:
        raise ValueError("A completed offline model pair is required")

    def probability(beta, width):
        if (type(beta) is not tuple or len(beta) != width + 1
                or not all(type(b) is float and isfinite(b) for b in beta)):
            raise ValueError("Invalid offline fit")
        try:
            score = fsum(map(mul, beta, (1., *features[:width])))
        except OverflowError:
            raise ValueError("Invalid offline score") from None
        if not isfinite(score):
            raise ValueError("Invalid offline score")
        tail = exp(-abs(score))
        return (1 if score >= 0 else tail) / (1 + tail)

    result = {}
    for name, arm, width in (("control", model.control, 6), ("with_stop", model.with_stop, 7)):
        if type(arm) is not _Stages:
            raise ValueError("Incomplete offline model pair")
        rise = probability(arm.sale, width)
        result[name] = {"sale_rise_probability": rise,
                        "profit_probability": rise * probability(arm.conditional, width)}
    return result
