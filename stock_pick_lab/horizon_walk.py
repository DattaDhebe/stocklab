"""Compare past forecast errors on later, never revised, ranked offers."""

from collections import Counter, deque
from copy import copy, deepcopy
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
from .horizon_updates import AnnualUpdates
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
    year_start: dict | None = None

    def report(self):
        return {
            "status": self.status, "training_through": self.through.isoformat() if self.through else None,
            "training_sales": self.sales, "training_dates": self.dates, "feature": float(self.feature),
            "models": {k: _display(v) for k, v in self.models.items()} if self.models else None,
            **({"year_start": _display(self.year_start)} if self.year_start else {}),
        }


def _comparisons():
    return {key: Comparison() for key in _COSTS}


class AdjustedSales:
    """Score a subset of offers from one walk without changing the fit."""

    def __init__(self):
        self._overall = _comparisons()
        self._years = {}
        self._states = Counter()

    def observe(self, decision, outcomes):
        self._states[decision.status] += 1
        if decision.status != "adjusted":
            return
        year = str(decision.day.year)
        if year not in self._years:
            self._years[year] = _comparisons()
        for cost in _COSTS:
            sale = outcomes[cost] if outcomes is not None else None
            for groups in (self._overall, self._years[year]):
                groups[cost].observe(decision.models, sale, signal=decision.day)

    def report(self):
        return {
            "mature_forecasts": dict(self._states),
            **{k: comparison.report() for k, comparison in self._overall.items()},
            "by_signal_year": {
                year: {k: comparison.report() for k, comparison in groups.items()}
                for year, groups in self._years.items()
            },
        }


class _TrainingWindow:
    """Bind reused receipts to one original offer. Never retain a market in the fitted cohort."""

    def __init__(self, view, row, period, terms, capital, levels, retry_after_receipt, *, original_view=None):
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
        self._coverage = coverage(self.view, row, self.signal, period)
        # A recovery projection can isolate a former listing. Preserve the
        # original audit from before the isolation as well as the usable prefix.
        self._original = (coverage(original_view, row, self.signal, period)
                          if original_view is not None and original_view is not view else self._coverage)
        self._checked = {}

    def check_path(self, signal, terminal, audit):
        _require(signal == self.signal and terminal == self.period[-1] and _same(audit, self._original),
                 "Changed training window or coverage")

    def interrupted_at(self, prefix):
        # A sale observable by maturity can still depend on a correction
        # received after the final intact decision. It cannot replace a refusal.
        audit = self._coverage
        _require(not audit["complete"] and audit["first_gap"] == prefix["first_gap"]
                 and audit["reason"] == prefix.get("reason"), "Changed training interruption")
        return _boundary(self.view.evidence, self.row["ticker"], self.period, _day(audit["first_gap"]))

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
            _require(_same(sale, expected), "Training sale differs from the original execution")
            self._checked[cost] = expected
            return
        _require(_same(sale, self._checked[cost]), "Changed training sale")

    def check_incomplete(self, cost, sale, boundary):
        """Preserve the actual reason and timing even when no label is available."""
        _require(self.terms[cost].multiple == _COSTS.index(cost) + 1, "Mismatched training cost case")
        if cost not in self._checked:
            expected = _simulate(
                self.view, self.row, self.signal, self.period, self.terms[cost], self.capital, self.levels,
                interrupt_at=boundary, retry_after_receipt=self.retry)
            _require(_same(sale, expected), "Incomplete training outcome differs from the original execution")
            self._checked[cost] = expected
            return
        _require(_same(sale, self._checked[cost]), "Changed incomplete training receipt")


class WalkForward:
    """Per-horizon, per-book replay. Only terminal-vintage observations enter this class."""

    def __init__(self, *, fit=None, compare_updates=False):
        self.fit = PriorSales() if fit is None else fit
        self._updates = AnnualUpdates() if compare_updates else None
        self._waiting = deque()
        self._first_year = self._day = self._last_release = None
        self._scores = AdjustedSales()
        self._issued = []
        self._end = None

    def begin(self, signal):
        """Release whole earlier cohorts before seeing scores for this signal."""
        _require(type(signal) is date and (self._day is None or signal > self._day),
                 "Signal dates must increase")
        if self._first_year is None:
            self._first_year = signal.year
        if self._updates and (self._day is None or self._day.year != signal.year):
            cutoff = date(signal.year, 1, 1)
            self._release(cutoff)
            self._updates.start(cutoff, self._last_release, self.fit, warmup=self._first_year == signal.year)
        self._day = signal
        self._end = None
        self._issued.clear()
        self._release(signal)

    def _release(self, cutoff):
        while self._waiting and self._waiting[0][0] < cutoff:
            self._last_release, rows = self._waiting.popleft()
            self.fit.add_batch(rows)

    def project(self, direction, prior, forecast, *, first_offer=False):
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
        anchored = None
        if self._updates:
            anchored = self._updates.project(self._day, forecast, x, models["score"] if models else None,
                                             first_offer=first_offer)
        decision = _Decision(self._day, self._last_release, fit["sales"], fit["dates"], status, x, models, anchored)
        # The frozen dataclass still contains mutable model dictionaries.
        # Only the current signal's projections need to survive until scoring.
        self._issued.append(deepcopy(vars(decision)))
        return decision

    @research_arithmetic()
    def record(self, decision, terminal, original, *, pre_gap=None, extra_feature=None, window=None):
        """Queue ordinary original errors and score both cost cases on matched sales."""
        _require(isinstance(decision, _Decision) and decision.day == self._day
                 and type(terminal) is date and terminal > self._day,
                 "Wrong signal or terminal date")
        _require(decision.through == self._last_release and (decision.through is None or decision.through < self._day)
                 and decision.sales == self.fit.sales and decision.dates == self.fit.dates
                 and any(_same(vars(decision), issued) for issued in self._issued),
                 "Changed projection or released training sample")
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
        complete = original["coverage"]["complete"]
        if complete:
            _require(all(original["coverage"].get(k) is None for k in ("reason", "first_gap")),
                     "Training coverage contradicts an interruption")
        if window is not None:
            window.check_path(decision.day, terminal, original["coverage"])
        gap = boundary = None
        if pre_gap is not None:
            gap = _day(pre_gap["first_gap"])
            _require(not complete and decision.day < gap <= terminal, "Unexpected interruption date")
            if window is not None:
                boundary = window.interrupted_at(pre_gap)
                gap = boundary[0]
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
                    if window is not None:
                        window.check_incomplete(cost, result, boundary)
            ordinary, stress = outcomes["normal"], outcomes["doubled"]
            _require(all(type(ordinary[k]) is type(stress[k]) and ordinary[k] == stress[k]
                         for k in _OFFER.intersection(ordinary, stress)), "Mismatched training offers")
        if self._end is None:
            _require(not self._waiting or self._waiting[-1][0] < terminal, "Reversed terminal dates")
            self._end = terminal
        _require(terminal == self._end, "Different terminal dates in one batch")
        self._scores.observe(decision, outcomes)
        if not decision.models or outcomes is None:
            return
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
            **({"annual_updates": self._updates.report()} if self._updates else {}),
            **self._scores.report(),
        }
