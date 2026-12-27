"""Compare past forecast errors on later, never revised, ranked offers."""

from collections import Counter, deque
from copy import copy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .economics import _bar_at
from .evidence import _day, _require
from .horizon_comparison import Comparison
from .horizon_coverage import coverage
from .horizon_interruptions import _boundary
from .horizon_learning import PriorSales, revise, score_feature
from .horizon_metrics import _check_exit
from .horizon_sale import _Position, _simulate
from .sale_integrity import _OFFER, check_incomplete
from .sale_labels import _same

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


class _TrainingWindow:
    """Bind reused receipts to one original offer. Never retain a market in the fitted cohort."""

    def __init__(self, view, row, period, terms, capital, levels, retry_after_receipt):
        _require(len(period) in (15, 90) and len(view.sessions) > len(period)
                 and view.as_of == period[-1] and view.evidence.cutoff == view.evidence.standard_decision
                 and view.sessions[-len(period):] == period, "Expected the original training window")
        self.period = period
        self.signal = view.sessions[-len(period) - 1]
        self.row, self.terms = row, terms
        self.capital, self.levels, self.retry = capital, levels, retry_after_receipt
        # Avoid a search of the entire study calendar for every action review.
        self.view = copy(view)
        self.view.evidence = copy(view.evidence)
        self.view.sessions = self.view.evidence.sessions = (self.signal, *period)
        self.actions = {a["ex_date"] for a in view.evidence.actions.get(row["ticker"], ())}
        self._checked = {}

    def interrupted_at(self, prefix):
        # A sale observable by maturity can still depend on a correction
        # received after the final intact decision. It cannot replace a refusal.
        audit = coverage(self.view, self.row, self.signal, self.period)
        _require(not audit["complete"] and audit["first_gap"] == prefix["first_gap"]
                 and audit["reason"] == prefix.get("reason"), "Changed training interruption")
        return _boundary(self.view.evidence, self.row["ticker"], self.period, _day(audit["first_gap"]))[0]

    def check(self, signal, terminal, cost, sale):
        _require("entry_day" in sale, "Missing training execution receipt")
        end = _day(sale["day"])
        _require(signal == self.signal and terminal == self.period[-1] and end in self.period
                 and self.view.evidence.issuers.get(self.row["ticker"]) == self.row["issuer"]
                 and self.terms[cost].multiple == _COSTS.index(cost) + 1,
                 "Mismatched training sale or cost case")
        if cost not in self._checked:
            lot = _Position(self.view, self.row, signal, self.period, self.terms[cost],
                            self.capital, self.levels, retry_after_receipt=self.retry)
            bars = self.view.series[lot.ticker]
            expected = None
            for i, day in enumerate(self.period):
                if day > end:
                    break
                bar = _bar_at(bars, lot.ticker, day)
                _require(bar is not None, "Missing training sale bar")
                # On the original vintage every receipt is already bounded by
                # maturity. Quiet interior sessions cannot affect bills, shares
                # or triggers. Check ties with the exact levels in session().
                if (i and day < terminal and day not in self.actions and not lot.result["target_trigger_day"]
                        and bar.low > float(lot.stop) and bar.high < float(lot.target)):
                    continue
                expected = lot.session(self.period[i - 1] if i else signal, day, not i, day == terminal)
                if expected is not None:
                    break
            self._checked[cost] = expected
        # Both the ordinary and expanded training pass can reuse this check.
        # Quantities, attempted dates and proceeds may differ between costs.
        _require(_same(sale, self._checked[cost]), "Training sale differs from the original execution")

    def check_refusal(self, signal, terminal, cost, sale, gap):
        """Verify the original decision or first open without inspecting a later exit."""
        _require(signal == self.signal and terminal == self.period[-1]
                 and self.terms[cost].multiple == _COSTS.index(cost) + 1,
                 "Mismatched training refusal or cost case")
        if cost not in self._checked:
            boundary = self.period[1] if gap is None else min(gap, self.period[1])
            self._checked[cost] = _simulate(
                self.view, self.row, signal, self.period, self.terms[cost], self.capital, self.levels,
                interrupt_at=(boundary, None), retry_after_receipt=self.retry)
        _require(_same(sale, self._checked[cost]), "Training refusal differs from the original opening")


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
    def record(self, decision, terminal, original, *, pre_gap=None, extra_feature=None, window=None):
        """Queue ordinary original errors and score both cost cases on matched sales."""
        _require(decision.day == self._day and type(terminal) is date and terminal > self._day,
                 "Wrong signal or terminal date")
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
        complete = original["coverage"]["complete"]
        if complete:
            _require(all(original["coverage"].get(k) is None for k in ("reason", "first_gap")),
                     "Training coverage contradicts an interruption")
        gap = None
        if pre_gap is not None:
            gap = _day(pre_gap["first_gap"])
            _require(not complete and decision.day < gap <= terminal, "Unexpected interruption date")
            if window is not None:
                gap = window.interrupted_at(pre_gap)
        outcomes = original if complete else pre_gap
        if outcomes is not None:
            for cost in _COSTS:
                result = outcomes.get(cost)
                _require(isinstance(result, dict) and result.get("status") in
                         ("completed", "unresolved", "skipped", "unfilled"), "Invalid original sale status")
                if result["status"] == "completed":
                    _check_exit(result)
                    _require(result.get("signal_date", self._day.isoformat()) == self._day.isoformat()
                             and ("signal_date" not in result or "day" not in result or _day(result["day"]) <= terminal)
                             and type(result.get("win")) is bool and result.get("gross_return") is not None,
                             "Incomplete or mismatched training label")
                    if pre_gap is not None:
                        _require(decision.day < _day(result["day"]) < gap, "Sale must precede the interruption")
                    if window is not None:
                        window.check(decision.day, terminal, cost, result)
                    else:
                        # Only compact statistical rows lack an execution trail.
                        _require("entry_day" not in result, "Missing original training window")
                else:
                    check_incomplete(result)
                    if window is not None and result["status"] in ("skipped", "unfilled"):
                        window.check_refusal(decision.day, terminal, cost, result, gap)
            ordinary, stress = outcomes["normal"], outcomes["doubled"]
            _require(all(type(ordinary[k]) is type(stress[k]) and ordinary[k] == stress[k]
                         for k in _OFFER.intersection(ordinary, stress)), "Mismatched training offers")
        if self._end is None:
            _require(not self._waiting or self._waiting[-1][0] < terminal, "Reversed terminal dates")
            self._end = terminal
        _require(terminal == self._end, "Different terminal dates in one batch")
        self._states[decision.status] += 1
        if not decision.models or outcomes is None:
            return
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
