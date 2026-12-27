"""Incremental statistics on the same completed sales for four frozen model rules."""

from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_metrics import _check_exit, _number, _ratio

_MODELS = ("prior", "original", "offset", "score")
_HALF = Decimal(".5")
_ZERO = Decimal(0)


def _prediction(row):
    _require(isinstance(row, dict) and type(row.get("judgment")) is str and row["judgment"],
             "Supply a judgment for each model")
    gross, rise, profit = (row.get(k) for k in ("gross", "sale_rise", "profit"))
    _require(all(type(x) is Decimal and x.is_finite() and x.adjusted() <= 308
                 and x.as_tuple().exponent >= -1300 for x in (gross, rise, profit)),
             "Expected three finite decimal predictions within the model precision")
    _require(0 <= rise <= 1 and 0 <= profit <= 1, "Expected probabilities between zero and one")
    return gross, rise, profit, row["judgment"] == "kept"


def _outcome(sale):
    _require(isinstance(sale, dict) and sale.get("status") == "completed", "Expected a completed sale")
    _check_exit(sale)
    gross, change, pnl = (_number(sale.get(k)) for k in ("gross_return", "net_return", "net_pnl"))
    _require(min(gross, change) >= -1 and sale.get("sale_rise") is (gross > 0)
             and sale.get("win") is (pnl > 0) and (change > 0) == (pnl > 0) and (change < 0) == (pnl < 0),
             "Inconsistent sale outcomes")
    return gross, change, pnl


@dataclass
class _Economics:
    count: int = 0
    wins: int = 0
    losses: int = 0
    gains: Decimal = _ZERO
    lost: Decimal = _ZERO
    returns: Decimal = _ZERO

    def add(self, change, pnl):
        self.count += 1
        self.wins += pnl > 0
        self.losses += pnl < 0
        self.gains += max(pnl, 0)
        self.lost += max(-pnl, 0)
        self.returns += change

    def report(self):
        return {
            "count": self.count, "wins": self.wins, "losses": self.losses,
            "breakeven": self.count - self.wins - self.losses,
            "net_win_rate_pct": _ratio(100 * self.wins, self.count),
            "mean_net_return_pct": _ratio(100 * self.returns, self.count),
            "mean_net_pnl": _ratio(self.gains - self.lost, self.count),
            "profit_factor": _ratio(self.gains, self.lost),
        }


@dataclass
class _Event:
    correct: int = 0
    squared: Decimal = _ZERO

    def add(self, probability, observed):
        self.correct += (probability >= _HALF) == observed
        self.squared += (probability - int(observed)) ** 2

    def report(self, n):
        return {"scored": n, "correct": self.correct, "accuracy_pct": _ratio(100 * self.correct, n),
                "brier": _ratio(self.squared, n)}


@dataclass
class _Model:
    bias: Decimal = _ZERO
    squared: Decimal = _ZERO
    sale_rise: _Event = field(default_factory=_Event)
    profit: _Event = field(default_factory=_Event)
    kept: _Economics = field(default_factory=_Economics)

    def report(self, n):
        return {"gross_mse_pp2": _ratio(self.squared, n), "gross_bias_pp": _ratio(self.bias, n),
                "sale_rise": self.sale_rise.report(n), "profit": self.profit.report(n),
                "kept": self.kept.report()}


class Comparison:
    """Give each matched sale one observation. Positive bias means predicted minus realized gross."""

    def __init__(self):
        self._completed = 0
        self._models = {key: _Model() for key in _MODELS}
        self._groups = {key: _Economics() for key in ("added", "removed", "shared", "none")}
        self._difference = _ZERO

    @research_arithmetic()
    def add(self, predictions, sale):
        """Validate the entire matched observation before touching any accumulator."""
        _require(isinstance(predictions, dict) and predictions.keys() == self._models.keys(),
                 "Expected prior, original, offset and score forecasts on every sale")
        estimates = {name: _prediction(predictions[name]) for name in _MODELS}
        gross, change, pnl = _outcome(sale)
        # Preserve small paired changes even when large, almost equal losses
        # round to identical display values. Frozen decimals may have 1300 places.
        with localcontext(prec=3300):
            errors = {k: 100 * (row[0] - gross) for k, row in estimates.items()}
            squared = {k: value * value for k, value in errors.items()}
            _require(all(isfinite(float(x)) for x in squared.values()), "Gross error outside numeric range")
            for name, model in self._models.items():
                _, rise, profit, kept = estimates[name]
                model.bias += errors[name]
                model.squared += squared[name]
                model.sale_rise.add(rise, gross > 0)
                model.profit.add(profit, pnl > 0)
                if kept:
                    model.kept.add(change, pnl)
            before, after = estimates["original"][3], estimates["score"][3]
            if before:
                group = "shared" if after else "removed"
            else:
                group = "added" if after else "none"
            self._groups[group].add(change, pnl)
            self._difference += squared["score"] - squared["original"]
            self._completed += 1

    @research_arithmetic()
    def report(self) -> dict:
        """Return new JSON-safe summaries. Each kept group uses its own cash results."""
        n = self._completed
        return {
            "completed": n,
            "models": {key: model.report(n) for key, model in self._models.items()},
            "score_minus_original": {
                "paired": n, "gross_mse_change_pp2": _ratio(self._difference, n),
                **{key: group.report() for key, group in self._groups.items()},
            },
        }
