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

    def __init__(self, limit, first_year, *, gross_correction=False, stop_correction=False, recency=False,
                 breadth_gap=False):
        super().__init__(limit, first_year, PriorSales(scaled_return=stop_correction),
                         SpacingSample, "issuer-training-spacing-v1")
        self.gross = self.stop = None
        self.recent = self.breadth = None
        if breadth_gap:
            from .breadth_study import BreadthStudy
            self.breadth = BreadthStudy(limit, first_year)
        if recency:
            from .recency import RecencyStudy
            self.recent = RecencyStudy(limit, first_year)
        if gross_correction or stop_correction:
            from .gross_correction import GrossCorrection
            self.gross = GrossCorrection(limit, first_year)
            if stop_correction:
                self.stop = GrossCorrection(limit, first_year, stop=True)
        self._reserved = {}
        self._count = 0
        self._first_refit = self._first_spaced = self._deadline = None

    def begin(self, day, *, breadth=None):
        if self.breadth:
            self.breadth.begin(day, breadth)
        super().begin(day)
        if self.recent:
            self.recent.begin(day)
        if self.gross:
            self.gross.begin(day)
        if self.stop:
            self.stop.begin(day)

    @research_arithmetic()
    def project(self, rank, row, forecast, refit, end, *, levels=None):
        day = self._day
        _require(isinstance(day, date) and refit.day == day and type(end) is date and end > day
                 and type(rank) is int and 1 <= rank <= 3 and not self._seen
                 and rank > max(self._offers, default=0), "Project in rank order before observing a sale")
        _require(self._deadline is None or (end == self._deadline if self._offers else end > self._deadline),
                 "Expected one increasing training deadline per signal")
        issuer = _label(row["issuer"])
        plan = None
        if self.stop:
            from .gross_correction import StopPlan
            plan = StopPlan.from_offer(row, levels)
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
        if self.recent:
            self.recent.project(item, models, refit.feature, forecast)
        if self.breadth:
            self.breadth.project(item, models, refit.feature, forecast)
        if self.gross:
            self.gross.project(item, models, fit["score"][0] if active else Decimal(0))
        if self.stop:
            self.stop.project(item, models, fit["scaled_return"] if active else Decimal(0),
                              plan=plan, percentage=self.gross.estimate(rank))
        self._remember(rank, item, models, (refit.feature, plan))

    def _training_inputs(self, inputs, base, normal):
        # Attach the training signal's own width, even after several more
        # batches have arrived. The extra target never enters either vote.
        feature, plan = inputs
        error = normal[0] - base["gross"] if self.gross else Decimal(0)
        if plan is not None:
            return feature, plan.scale(error, to_units=True), error
        return feature, error

    def observe(self, rank, end, outcomes, interrupted):
        results = super().observe(rank, end, outcomes, interrupted)
        if self.recent:
            self.recent.observe(rank, end, outcomes, interrupted)
        if self.breadth:
            self.breadth.observe(rank, end, outcomes, interrupted)
        if self.gross:
            self.gross.observe(rank, results)
        if self.stop:
            self.stop.observe(rank, results)

    def funding(self, rank):
        item, models, _ = self._offers[rank]
        vote = {"delayed": models["delayed"]["judgment"] if models else "abstained",
                "spaced": models["spaced"]["judgment"] if models else "abstained",
                "spacing_active": item["status"] == "adjusted", "refit_active": item["refit_status"] == "adjusted",
                "spacing_models": models}
        if self.gross:
            vote.update(gross_fit=vote["spaced"], gross_estimate=self.gross.estimate(rank))
        if self.stop:
            vote.update(stop_fit=vote["spaced"], stop_estimate=self.stop.estimate(rank))
        if self.recent:
            vote.update(self.recent.funding(rank))
        if self.breadth:
            vote.update(self.breadth.funding(rank))
        return vote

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
