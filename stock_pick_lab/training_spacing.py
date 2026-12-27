"""Test non-overlapping training windows while scoring every original offer."""

from datetime import date
from decimal import Decimal

from .arithmetic import research_arithmetic
from .evidence import _label, _require
from .forecast_deviation import _MatchedStudy
from .horizon_learning import PriorSales, revise
from .horizon_walk import _display
from .positive_feedback import _change
from .spacing_metrics import SpacingSample, check_vote


class TrainingSpacing(_MatchedStudy):
    """A separate reservation calendar for each horizon, independent of outcomes."""

    def __init__(self, limit, first_year):
        super().__init__(limit, first_year, PriorSales(), SpacingSample, "issuer-training-spacing-v1")
        self._reserved = {}
        self._count = 0
        self._first_refit = self._first_spaced = self._deadline = None

    @research_arithmetic()
    def project(self, rank, row, forecast, refit, end):
        day = self._day
        _require(isinstance(day, date) and refit.day == day and type(end) is date and end > day
                 and type(rank) is int and 1 <= rank <= 3 and not self._seen
                 and rank > max(self._offers, default=0), "Project in rank order before observing a sale")
        _require(self._deadline is None or (end == self._deadline if self._offers else end > self._deadline),
                 "Expected one increasing training deadline per signal")
        issuer = _label(row["issuer"])
        prior_deadline = self._reserved.get(issuer)
        reserve = prior_deadline is None or day > prior_deadline
        baseline = refit.status == "adjusted"
        fit = self._fit.predict(refit.feature)
        _require(fit["sales"] <= refit.sales and fit["dates"] <= refit.dates,
                 "Spaced training cannot see extra observations")
        active = refit.models is not None and day.year > self._first and fit["eligible"]
        _require(not active or baseline, "Spaced training cannot activate before its control")
        models = None
        before = after = status = "abstained"
        positive = forecast["judgment"] == "kept"
        if refit.models:
            status = "adjusted" if active else "warmup_year" if day.year == self._first else "insufficient_history"
            original, score = refit.models["original"], refit.models["score"]
            # Change only the two binary probabilities. The control's gross
            # estimate stays fixed even when the spaced fit has too few sales.
            candidate = revise(forecast, fit["score"]) if active else original
            spaced = dict(candidate, gross=score["gross"])
            models = {"prior": refit.models["prior"], "original": original, "refit": score,
                      "delayed": score if active else spaced, "spaced": spaced}
            before, after = score["judgment"], spaced["judgment"]
        check_vote({"spacing_models": models, "spacing_active": active, "refit_active": baseline,
                    "original": forecast["judgment"], "refit": before, "spaced": after,
                    "delayed": before if active else after})
        self._deadline = end
        if reserve:
            self._reserved[issuer] = end
            self._count += 1
        if baseline and self._first_refit is None:
            self._first_refit = str(day)
        if active and self._first_spaced is None:
            self._first_spaced = str(day)
        item = {
            "signal_date": str(day), "ticker": row["ticker"], "issuer": issuer, "rank": rank,
            "scheduled_end": str(end), "training_reserved": reserve,
            "previous_deadline": str(prior_deadline) if prior_deadline else None,
            "status": status, "training_sales": fit["sales"], "training_dates": fit["dates"],
            "training_through": str(self._through) if self._through else None,
            "refit_status": refit.status, "refit_sales": refit.sales, "refit_dates": refit.dates,
            "models": {k: _display(v) for k, v in models.items()} if models else None,
            "annual_positive": positive, "confirmation": _change(positive, before, after),
        }
        # PriorSales accepts three residuals. Gross is deliberately never fitted here.
        self._remember(rank, item, models, (refit.feature, Decimal(0)))

    def funding(self, rank):
        item, models, _ = self._offers[rank]
        return {"delayed": models["delayed"]["judgment"] if models else "abstained",
                "spaced": models["spaced"]["judgment"] if models else "abstained",
                "spacing_active": item["status"] == "adjusted", "refit_active": item["refit_status"] == "adjusted",
                "spacing_models": models}

    def report(self):
        base = super().report()
        # A scored repeat can be a completed sale even though the entire
        # date was excluded from the training set.
        unused = base.pop("dates_without_completed_sale")
        return {
            **base,
            "training": {
                "reserved": self._count, "skipped_repeats": self._states.total() - self._count,
                "issuers": len(self._reserved), "released_sales": self._fit.sales,
                "released_dates": self._fit.dates, "first_refit": self._first_refit,
                "first_spaced": self._first_spaced,
                "dates_without_training_sale": unused,
                "awaiting_release": sum(len(batch) for _, batch in self._pending),
            },
        }
