"""Descriptive statistics for complete, independent historical observation windows."""

import re
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from sys import float_info

from .arithmetic import research_arithmetic
from .evidence import _require
from .replay import _wilson

_HALF = Decimal("0.5")
_OUTCOMES = ("net_pnl", "net_return", "gross_return", "sale_rise", "win")


def _number(value):
    _require(type(value) in (float, int) and -float_info.max <= value <= float_info.max,
             "Expected a finite number")
    return Decimal(str(value))


def _ratio(total, count):
    if not count:
        return None
    value = float(Decimal(total) / count)
    _require(isfinite(value), "Horizon metric outside numeric range")
    return value


def _probability(value):
    p = _number(value)
    _require(0 <= p <= 1, "Expected a probability in [0, 1]")
    return p


def _estimate(row, target):
    key = target + "_probability"
    value, exact = row.get(key), row.get(key + "_exact")
    if value is None and exact is None:
        return None
    p = _probability(value)
    if exact is None:
        return p
    # estimate() emits fixed-point text. A displayed 0.5 can be a negative call.
    _require(isinstance(exact, str) and re.fullmatch(r"-?[01](?:\.[0-9]{1,1300})?", exact),
             "Invalid exact forecast probability")
    probability = Decimal(exact)
    _require(0 <= probability <= 1 and float(probability) == value, "Inconsistent forecast probability")
    return probability


@dataclass
class _Forecast:
    scored: int = 0
    correct: int = 0
    positives: int = 0
    calls: int = 0
    hits: int = 0
    prior_correct: int = 0
    error: Decimal = Decimal(0)
    prior_error: Decimal = Decimal(0)

    def add(self, forecast, target, actual):
        probability = _estimate(forecast, target)
        if probability is None:
            return
        prior = _probability(forecast.get(target + "_prior"))
        call = probability >= _HALF
        self.scored += 1
        self.correct += call == actual
        self.positives += actual
        self.calls += call
        self.hits += call and actual
        self.prior_correct += (prior >= _HALF) == actual
        self.error += (probability - int(actual)) ** 2
        self.prior_error += (prior - int(actual)) ** 2

    def report(self, completed):
        return {
            "scored": self.scored, "abstained": completed - self.scored,
            "correct": self.correct, "accuracy_pct": _ratio(100 * self.correct, self.scored),
            "actual_positives": self.positives, "positive_calls": self.calls, "correct_positive_calls": self.hits,
            "precision": _ratio(self.hits, self.calls), "recall": _ratio(self.hits, self.positives),
            "brier": _ratio(self.error, self.scored), "prior_brier": _ratio(self.prior_error, self.scored),
            "prior_correct": self.prior_correct, "always_negative_correct": self.scored - self.positives,
        }


@research_arithmetic()
def summarize(observations) -> dict:
    """Count every supplied status. Score only completed sales on complete paths.

    Each observation supplies a frozen estimate with priors, a replayed sale
    and a benchmark return fraction or None. Sales can overlap and each has
    its own budget. These averages do not represent a funded account.
    """
    states = dict.fromkeys(("completed", "unfilled", "skipped", "unresolved"), 0)
    profit, sale_rise = _Forecast(), _Forecast()
    wins = losses = rises = matched = outperformed = 0
    gains = lost = returns = paired = benchmark = Decimal(0)
    for forecast, sale, reference in observations:
        _require(isinstance(sale, dict) and isinstance(forecast, dict), "Expected a forecast and sale")
        status = sale.get("status")
        _require(isinstance(status, str) and status in states, "Invalid sale status")
        states[status] += 1
        if status != "completed":
            _require(all(sale.get(key) is None for key in _OUTCOMES), "Unexpected outcome without a sale")
            continue

        pnl, change = _number(sale.get("net_pnl")), _number(sale.get("net_return"))
        win, rose = sale.get("win"), sale.get("sale_rise")
        _require(type(rose) is bool and win is (pnl > 0) and (change > 0) == win
                 and (change < 0) == (pnl < 0), "Inconsistent sale labels")
        wins += win
        losses += pnl < 0
        rises += rose
        gains += max(pnl, 0)
        lost += max(-pnl, 0)
        returns += change
        profit.add(forecast, "profit", win)
        sale_rise.add(forecast, "sale_rise", rose)
        if reference is not None:
            index_return = _number(reference)
            matched += 1
            paired += change
            benchmark += index_return
            outperformed += change > index_return

    completed = states["completed"]
    return {
        "available": bool(completed), "states": states, "completed": completed, "wins": wins,
        "losses": losses, "breakeven": completed - wins - losses, "sale_rises": rises,
        "net_win_rate_pct": _ratio(100 * wins, completed), "wilson_95_pct": _wilson(wins, completed),
        "mean_net_return_pct": _ratio(100 * returns, completed), "mean_net_pnl": _ratio(gains - lost, completed),
        "profit_factor": _ratio(gains, lost),
        "benchmark": {
            "matched": matched, "unmatched": completed - matched, "outperformed": outperformed,
            "mean_net_return_pct": _ratio(100 * paired, matched),
            "mean_benchmark_return_pct": _ratio(100 * benchmark, matched),
            "mean_excess_pp": _ratio(100 * (paired - benchmark), matched),
        },
        "sale_rise_forecast": sale_rise.report(completed), "profit_forecast": profit.report(completed),
    }
