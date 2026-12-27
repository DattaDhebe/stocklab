"""Estimate residual bias on original positive calls using earlier isolated outcomes."""

from collections import Counter, deque
from copy import deepcopy
from datetime import date
from decimal import Decimal
from fractions import Fraction

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_learning import _decimal, revise
from .horizon_walk import _display
from .positive_metrics import Comparison
from .validation import _digest

_PENALTY = 120
_MIN_DATES = 25
_TARGETS = ("sale_rise", "profit")
_STATES = ("abstained", "not_positive", "warmup_year", "insufficient_history",
           "insufficient_positive_dates", "adjusted")
_CHANGES = ("original_rejection", "retained", "removed", "added", "both_vetoed")


def _correct(forecast, score, offsets):
    """Use the original decision test on corrected Score probabilities. Keep its gross estimate."""
    candidate = forecast.copy()
    for target in _TARGETS:
        candidate[target + "_probability"] = float(score[target])
        candidate[target + "_probability_exact"] = str(score[target])
    updated = revise(candidate, (Decimal(0), *offsets))
    updated["gross"] = score["gross"]
    return updated


def _change(positive, before, after):
    if not positive:
        return "original_rejection"
    if before == "kept":
        return "retained" if after == "kept" else "removed"
    return "added" if after == "kept" else "both_vetoed"


class Feedback:
    """One horizon, with every projection made before observing any sale on its signal date."""

    def __init__(self, limit, first_signal_year=None):
        self._comparison = Comparison()
        self._states, self._changes = Counter(), Counter()
        self._details = deque(maxlen=limit)
        self._pending = deque()
        self._ids = []
        self._offers = {}
        self._seen = set()
        self._warmup = first_signal_year
        self._day = self._terminal = self._through = None
        self._sales = self._dates = 0
        self._sums = [Fraction(0), Fraction(0)]

    def begin(self, day):
        _require(type(day) is date and (self._day is None or day > self._day), "Signals must increase")
        if self._warmup is None:
            self._warmup = day.year
        self._day = day
        self._offers.clear()
        self._seen.clear()
        while self._pending and self._pending[0][0] < day:
            self._through, errors = self._pending.popleft()
            self._sales += len(errors)
            self._dates += 1
            for i, values in enumerate(zip(*errors, strict=True)):
                self._sums[i] += sum(values) / len(errors)

    def _status(self, refit, positive):
        if not refit.models:
            return "abstained"
        if not positive:
            return "not_positive"
        if self._day.year == self._warmup:
            return "warmup_year"
        if refit.status != "adjusted" or refit.sales < 300 or refit.dates < 120:
            return "insufficient_history"
        if self._dates < _MIN_DATES:
            return "insufficient_positive_dates"
        return "adjusted"

    @research_arithmetic()
    def project(self, rank, row, forecast, refit):
        _require(refit.day == self._day and type(rank) is int and 1 <= rank <= 3
                 and rank not in self._offers and not self._seen and (refit.through is None or refit.through < self._day)
                 and self._sales <= refit.sales and self._dates <= refit.dates,
                 "Positive feedback requires the same original ranks and earlier Score labels")
        positive = forecast["judgment"] == "kept"
        status = self._status(refit, positive)
        offsets = (Decimal(0), Decimal(0))
        models = None
        before = after = "abstained"
        if refit.models:
            original, score = refit.models["original"], refit.models["score"]
            profit, rise = original["profit"], original["sale_rise"]
            _require(positive == (rise >= Decimal(".5") and Decimal(str(forecast["profit_prior"])) < profit <= rise),
                     "Original positive judgment changed")
            updated = score
            if status == "adjusted":
                offsets = tuple(_decimal(total / (self._dates + _PENALTY)) for total in self._sums)
                updated = _correct(forecast, score, offsets)
            models = {"original": original, "refit": score, "feedback": updated}
            before, after = score["judgment"], updated["judgment"]
        change = _change(positive, before, after)
        item = {
            "signal_date": self._day.isoformat(), "rank": rank, "ticker": row["ticker"], "issuer": row["issuer"],
            "status": status, "annual_positive": positive, "confirmation": change,
            "training_sales": self._sales, "training_dates": self._dates,
            "training_through": self._through.isoformat() if self._through else None,
            "score_training_sales": refit.sales, "score_training_dates": refit.dates,
            "score_training_through": refit.through.isoformat() if refit.through else None,
            "offsets": dict(zip(_TARGETS, map(float, offsets), strict=True)),
            "models": {k: _display(v) for k, v in models.items()} if models else None,
        }
        self._offers[rank] = item, models
        self._states[status] += 1
        self._changes[change] += 1
        self._ids.append(_digest(item))

    def projections(self):
        """Return detached display values for the current signal only, without outcome fields."""
        return [deepcopy(item) for item, _ in self._offers.values()]

    def funding(self, rank):
        """Only the vote may affect acceptance. Outcomes are attached separately after maturity."""
        _, models = self._offers[rank]
        vote = models["feedback"]["judgment"] if models else "abstained"
        return {"feedback": vote, "feedback_models": models, "isolated": None}

    def observe(self, rank, terminal, outcomes, interrupted):
        _require(rank in self._offers and rank not in self._seen and type(terminal) is date
                 and self._day < terminal and (self._terminal is None or
                 (terminal == self._terminal if self._seen else terminal > self._terminal)),
                 "Expected one sale per rank and a common increasing terminal")
        item, models = self._offers[rank]
        self._comparison.add(self._day.year, self._warmup, models, item["status"] == "adjusted", outcomes, interrupted)
        self._seen.add(rank)
        self._terminal = terminal
        self._details.append({**item, "end_date": terminal.isoformat(), "interrupted": interrupted,
                              "statuses": {k: outcomes[k]["status"] for k in ("normal", "doubled")}})
        sale = outcomes["normal"]
        if item["annual_positive"] and sale["status"] == "completed":
            # Freeze the error against the unmodified score at the original
            # signal. Neither the adjusted vote nor the funded sale is a label.
            score = models["refit"]
            errors = (int(sale["sale_rise"]) - Fraction(score["sale_rise"]),
                      int(sale["win"]) - Fraction(score["profit"]))
            if not self._pending or self._pending[-1][0] != terminal:
                self._pending.append((terminal, []))
            self._pending[-1][1].append(errors)

    def report(self):
        year = self._warmup
        comparison = self._comparison.report()
        return {
            "method": "original-positive-score-errors-v1", "warmup_year": year,
            "main_years": [year + 1, year + 2] if year else [], "follow_up_year": year + 3 if year else None,
            "minimum_score_sales": 300, "minimum_score_dates": 120,
            "minimum_positive_dates": _MIN_DATES, "penalty": _PENALTY,
            "projected": self._states.total(), "states": {k: self._states[k] for k in _STATES},
            "annual_positive": self._changes.total() - self._changes["original_rejection"],
            "confirmation_changes": {k: self._changes[k] for k in _CHANGES},
            "released_sales": self._sales, "released_dates": self._dates,
            "training_through": self._through.isoformat() if self._through else None,
            "last_projections": self.projections()[:self._details.maxlen], "projection_digest": _digest(self._ids),
            "details": list(self._details), "details_omitted": comparison["mature"] - len(self._details),
            "comparison": comparison, "automatic_promotion": False, "verified_accuracy": False,
            "verified_forward": False, "trading_authority": False,
        }
