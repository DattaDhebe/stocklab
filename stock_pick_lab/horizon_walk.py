"""Compare past forecast errors on later, never revised, ranked offers."""

from collections import Counter, deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import Comparison
from .horizon_learning import PriorSales, revise, score_feature
from .horizon_metrics import _check_exit

_ZERO = (Decimal(0),) * 3
_COSTS = ("normal", "doubled")


def _display(row):
    result = {key: float(row[key]) for key in ("gross", "sale_rise", "profit")}
    _require(all(map(isfinite, result.values())), "Correction outside display range")
    return {**result, "judgment": row["judgment"]}


@dataclass(frozen=True)
class _Decision:
    day: date
    through: date | None
    sales: int
    dates: int
    status: str
    feature: Decimal
    models: dict | None

    def report(self):
        return {
            "status": self.status, "training_through": self.through.isoformat() if self.through else None,
            "training_sales": self.sales, "training_dates": self.dates, "feature": float(self.feature),
            "models": {k: _display(v) for k, v in self.models.items()} if self.models else None,
        }


def _comparisons():
    return {key: Comparison() for key in _COSTS}


class WalkForward:
    """Per-horizon, per-book replay. Only terminal-vintage observations enter this class."""

    def __init__(self, *, fit=None):
        self.fit = PriorSales() if fit is None else fit
        self._waiting = deque()
        self._first_year = self._day = self._last_release = None
        self._overall = _comparisons()
        self._years = {}
        self._states = Counter()
        self._end = None

    def begin(self, signal):
        """Release whole earlier cohorts before seeing scores for this signal."""
        _require(type(signal) is date and (self._day is None or signal > self._day),
                 "Signal dates must increase")
        if self._first_year is None:
            self._first_year = signal.year
        self._day = signal
        self._end = None
        while self._waiting and self._waiting[0][0] < signal:
            self._last_release, rows = self._waiting.popleft()
            self.fit.add_batch(rows)

    def project(self, direction, prior, forecast):
        """Predict without receiving any outcome, including from another name on this date."""
        _require(self._day is not None, "Supply the original signal date")
        x = score_feature(direction, prior)
        fit = self.fit.predict(x)
        models = None
        if forecast["judgment"] == "abstained":
            status = "abstained"
        else:
            status = ("warmup_year" if self._day.year == self._first_year else
                      "adjusted" if fit["eligible"] else "insufficient_history")
            original = revise(forecast, _ZERO)
            _require(original["judgment"] == forecast["judgment"], "Changed original projection")
            baseline = {key: Decimal(str(forecast[key + "_prior"])) for key in ("gross", "sale_rise", "profit")}
            baseline["judgment"] = ("profit_above_sale_rise" if baseline["profit"] > baseline["sale_rise"]
                                    else "at_prior")
            models = {"prior": baseline, "original": original}
            for method in ("offset", "score"):
                models[method] = revise(forecast, fit[method]) if status == "adjusted" else original
        return _Decision(self._day, self._last_release, fit["sales"], fit["dates"], status, x, models)

    @research_arithmetic()
    def record(self, decision, terminal, original, *, pre_gap=None, extra_feature=None):
        """Queue ordinary original errors and score both cost cases on matched sales."""
        _require(decision.day == self._day and type(terminal) is date and terminal > self._day,
                 "Wrong signal or terminal date")
        complete = original["coverage"]["complete"]
        if pre_gap is not None:
            gap = date.fromisoformat(pre_gap["first_gap"])
            _require(not complete and decision.day < gap <= terminal, "Unexpected interruption date")
            for cost in _COSTS:
                result = pre_gap[cost]
                if result["status"] == "completed":
                    _require(decision.day < date.fromisoformat(result["day"]) < gap,
                             "Sale must precede the interruption")
        if complete or pre_gap is not None:
            for cost in _COSTS:
                result = (original if complete else pre_gap)[cost]
                if result["status"] == "completed":
                    _check_exit(result)
        if self._end is None:
            _require(not self._waiting or self._waiting[-1][0] < terminal, "Reversed terminal dates")
            self._end = terminal
        _require(terminal == self._end, "Different terminal dates in one batch")
        self._states[decision.status] += 1
        if not decision.models or not complete and pre_gap is None:
            return
        outcomes = original if complete else pre_gap
        if decision.status == "adjusted":
            name = str(self._day.year)
            if name not in self._years:
                self._years[name] = _comparisons()
            for cost in _COSTS:
                if outcomes[cost]["status"] == "completed":
                    for groups in (self._overall, self._years[name]):
                        groups[cost].add(decision.models, outcomes[cost])
        sale = outcomes["normal"]
        if sale["status"] == "completed":
            # Future training always uses the uncorrected forecast's residual.
            raw = decision.models["original"]
            with localcontext(prec=1600):
                row = (decision.feature, Decimal(str(sale["gross_return"])) - raw["gross"],
                       int(sale["sale_rise"]) - raw["sale_rise"], int(sale["win"]) - raw["profit"])
            if extra_feature is not None:
                # The augmented fit must see precisely the same date batches,
                # including earlier exits withheld until the ordinary terminal.
                row = (*row, extra_feature)
            if not self._waiting or self._waiting[-1][0] != terminal:
                self._waiting.append((terminal, []))
            self._waiting[-1][1].append(row)

    def report(self):
        return {
            "method": "prior-ranked-errors-v1", "automatic_promotion": False,
            "warmup_year": self._first_year, "minimum_sales": 300, "minimum_dates": 120,
            "last_signal": self._day.isoformat() if self._day else None,
            "training_through": self._last_release.isoformat() if self._last_release else None,
            "released_sales": self.fit.sales, "released_dates": self.fit.dates,
            "mature_forecasts": dict(self._states),
            **{k: comparison.report() for k, comparison in self._overall.items()},
            "by_signal_year": {
                year: {k: comparison.report() for k, comparison in groups.items()}
                for year, groups in self._years.items()
            },
        }
