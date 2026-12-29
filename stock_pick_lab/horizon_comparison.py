"""Incremental statistics on the same completed sales for four frozen model rules."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_metrics import _check_exit, _net_pnl, _number, _ratio
from .sale_integrity import check_incomplete

_MODELS = ("prior", "original", "offset", "score")
_TARGETS = ("sale_rise", "profit")
_HALF = Decimal(".5")
_ZERO = Decimal(0)


def _endpoint(total, n, candidates, upper):
    """Return the numerator and count for the most extreme nonempty mean.

    For exactly k additions, the k smallest minima attain the lower endpoint.
    Use the k largest maxima for the upper endpoint. Check every prefix,
    including zero additions when there are already observations.
    """
    numerator = best = total
    count = n
    for size, change in enumerate(sorted(candidates, reverse=upper), n + 1):
        numerator += change
        difference = numerator * count - best * size
        if not count or (difference > 0 if upper else difference < 0):
            best, count = numerator, size
    return best, count


def _sensitivity(total, n, unknown):
    """Each uncertain sale can add no grade, a negative grade or a positive grade."""
    def endpoint(upper):
        return _ratio(*_endpoint(total, n, (row[int(upper)] for row in unknown), upper))

    return {"observed": _ratio(total, n), "lower": endpoint(False), "upper": endpoint(True)}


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
    gross, change = (_number(sale.get(k)) for k in ("gross_return", "net_return"))
    pnl = _net_pnl(sale)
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
    kept_expected_wins: Decimal = _ZERO
    kept_squared_error: Decimal = _ZERO

    def add_kept(self, change, pnl, probability):
        self.kept.add(change, pnl)
        self.kept_expected_wins += probability
        self.kept_squared_error += (probability - int(pnl > 0)) ** 2

    def report(self, n, *, calibration=False):
        kept = self.kept.report()
        if calibration:
            # Subtract counts before scaling. Displayed percentages can round to a tie.
            with localcontext(prec=3300):
                gap = self.kept_expected_wins - self.kept.wins
                kept.update(mean_profit_probability_pct=_ratio(100 * self.kept_expected_wins, self.kept.count),
                            calibration_gap_pp=_ratio(100 * gap, self.kept.count),
                            profit_brier=_ratio(self.kept_squared_error, self.kept.count))
        return {"gross_mse_pp2": _ratio(self.squared, n), "gross_bias_pp": _ratio(self.bias, n),
                "sale_rise": self.sale_rise.report(n), "profit": self.profit.report(n),
                "kept": kept}


@dataclass
class _Date:
    """One original signal date, independent of the number of matched sales."""

    incomplete: bool = False
    sales: int = 0
    winner: bool = False
    selected: set = field(default_factory=set)
    errors: dict = field(default_factory=lambda: {key: [_ZERO, _ZERO] for key in ("original", "score")})
    uncertain: list = field(default_factory=list)

    def add(self, estimates, rise, profit):
        self.sales += 1
        self.winner |= profit
        for key, errors in self.errors.items():
            _, p, q, kept = estimates[key]
            errors[0] += (p - int(rise)) ** 2
            errors[1] += (q - int(profit)) ** 2
            if profit and kept:
                self.selected.add(key)


def _date_bounds(days, index, scored_dates):
    """A date with any observed sale always contributes one vote.

    First bound the mean within each date. A date with only unresolved
    observations can contribute its extreme mean or stay absent. Search
    those optional dates together before converting either limit to float.
    """
    def endpoint(upper):
        total = _ZERO
        optional = []
        for day in days:
            change = day.errors["score"][index] - day.errors["original"][index]
            if day.uncertain:
                candidates = (pair[index][int(upper)] for pair in day.uncertain)
                best, count = _endpoint(change, day.sales, candidates, upper)
                if not day.sales:
                    optional.append(best / count)
                    continue
                total += best / count
            elif day.sales:
                total += change / day.sales
        return _ratio(*_endpoint(total, scored_dates, optional, upper))

    return [endpoint(False), endpoint(True)]


def _by_date(days):
    # Keep a known label in the error comparison, but never classify an
    # interrupted date as one on which the screen missed every winning sale.
    complete = [d for d in days if not d.incomplete]
    winners = [d for d in complete if d.winner]
    scored = [d for d in days if d.sales]
    report = {
        "dates": len(days), "incomplete": len(days) - len(complete),
        "no_sales": sum(not d.sales for d in complete),
        "no_net_wins": sum(d.sales > 0 and not d.winner for d in complete),
        "with_net_win": len(winners), "scored_dates": len(scored), "score_minus_original": {},
    }
    for key in ("original", "score"):
        selected = sum(key in d.selected for d in winners)
        report[key] = {"selected_winner_dates": selected, "missed_winner_dates": len(winners) - selected}
    uncertain = any(d.uncertain for d in days)
    for i, target in enumerate(_TARGETS):
        for key in ("original", "score"):
            total = sum(d.errors[key][i] / d.sales for d in scored)
            report[key][target + "_brier"] = _ratio(total, len(scored))
        delta = sum((d.errors["score"][i] - d.errors["original"][i]) / d.sales for d in scored)
        observed = _ratio(delta, len(scored))
        bounds = [observed, observed] if scored else None
        if uncertain:
            bounds = _date_bounds(days, i, len(scored))
        report["score_minus_original"][target + "_brier_change"] = observed
        report["score_minus_original"][target + "_brier_bounds"] = bounds
    return report


class Comparison:
    """Give each matched sale one observation. Positive bias means predicted minus realized gross."""

    def __init__(self):
        self._completed = 0
        self._models = {key: _Model() for key in _MODELS}
        self._groups = {key: _Economics() for key in ("added", "removed", "shared", "none")}
        self._difference = _ZERO
        self._missing = dict.fromkeys(("skipped", "unfilled", "unresolved", "excluded"), 0)
        self._days = {}

    @research_arithmetic()
    def observe(self, predictions, sale, *, signal=None):
        """Retain every adjusted offer. None denotes a failed coverage check."""
        _require(signal is None or type(signal) is date, "Expected the original signal date")
        if sale is None:
            self._missing["excluded"] += 1
            self._days.setdefault(signal, _Date()).incomplete = True
            return
        _require(isinstance(sale, dict), "Expected a matched disposition")
        status = sale.get("status")
        if status == "completed":
            return self.add(predictions, sale, signal=signal)
        check_incomplete(sale)
        ranges = []
        if status == "unresolved":
            prior = _prediction(predictions["original"])
            revised = _prediction(predictions["score"])
            with localcontext(prec=3300):
                for a, b in zip(prior[1:3], revised[1:3], strict=True):
                    losses = [(b - label) ** 2 - (a - label) ** 2 for label in (0, 1)]
                    ranges.append((min(losses), max(losses)))
        self._missing[status] += 1
        day = self._days.setdefault(signal, _Date())
        if status == "unresolved":
            day.incomplete = True
            day.uncertain.append(ranges)

    @research_arithmetic()
    def add(self, predictions, sale, *, signal=None):
        """Validate the entire matched observation before touching any accumulator."""
        _require(signal is None or type(signal) is date, "Expected the original signal date")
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
                    model.add_kept(change, pnl, profit)
            before, after = estimates["original"][3], estimates["score"][3]
            if before:
                group = "shared" if after else "removed"
            else:
                group = "added" if after else "none"
            self._groups[group].add(change, pnl)
            self._difference += squared["score"] - squared["original"]
            self._days.setdefault(signal, _Date()).add(estimates, gross > 0, pnl > 0)
            self._completed += 1

    @research_arithmetic()
    def report(self) -> dict:
        """Return new JSON-safe summaries. Each kept group uses its own cash results."""
        n = self._completed
        changes = {}
        with localcontext(prec=3300):
            dated = _by_date(self._days.values()) if None not in self._days else None
            for i, target in enumerate(_TARGETS):
                unknown = [pair[i] for day in self._days.values() for pair in day.uncertain]
                before = getattr(self._models["original"], target)
                after = getattr(self._models["score"], target)
                delta = _sensitivity(after.squared - before.squared, n, unknown)
                changes[target + "_brier_change"] = delta["observed"]
                changes[target + "_brier_bounds"] = [delta["lower"], delta["upper"]] if n or unknown else None
        return {
            "completed": n, "adjusted_offers": n + sum(self._missing.values()),
            "by_date": dated,
            "dispositions": {"completed": n, **self._missing},
            "models": {key: model.report(n, calibration=True) for key, model in self._models.items()},
            "score_minus_original": {
                "paired": n, "gross_mse_change_pp2": _ratio(self._difference, n), **changes,
                **{key: group.report() for key, group in self._groups.items()},
            },
        }
