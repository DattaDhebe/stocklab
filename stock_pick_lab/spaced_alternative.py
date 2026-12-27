"""Matched probability comparisons that inherit the spaced learner's issuer reservations."""

from .deviation_metrics import _predictions
from .evidence import _require
from .forecast_deviation import _MatchedStudy
from .horizon_learning import judgment, revise
from .horizon_walk import _display
from .positive_feedback import _change
from .spacing_metrics import check_vote as check_spacing


def validate_pair(offer, sample, field):
    check_spacing(offer)
    models, control = offer.get(field), offer["spacing_models"]
    trial = sample.candidate
    _require(field in offer and (models is None) == (control is None), f"Missing paired {trial} forecasts")
    _predictions(models, sample.names)
    if models:
        for key, row in models.items():
            _require(row["judgment"] == judgment(row["sale_rise"], row["profit"], models["prior"]["profit"]),
                     f"{key} judgment differs from its exact probabilities")
        _require(all(models[k] == control[k] for k in sample.names[:-1])
                 and (offer["spacing_active"] or models[trial] == control["spaced"]),
                 f"{trial} changed its control or activated too soon")
    _require(offer.get(trial) == (models[trial]["judgment"] if models else "abstained"),
             f"{trial} judgment differs from its forecast")


class SpacedAlternative(_MatchedStudy):
    """Only the probability fit varies. Original gross estimates still drive sizing."""

    def __init__(self, limit, first_year, fit, sample, method):
        super().__init__(limit, first_year, fit, sample, method)
        self._sample = sample
        self._first_adjusted = None

    def _release(self, end, batch):
        self._fit.add_batch(end, batch)

    def project(self, control, forecasts, feature, forecast):
        rank = control["rank"]
        candidate_key = self._sample.candidate
        fit, explanation, inputs = self.estimate(feature)
        active = control["status"] == "adjusted"
        _require(self._day.isoformat() == control["signal_date"]
                 and control["training_through"] == (str(self._through) if self._through else None)
                 and control["training_sales"] == fit["sales"] and control["training_dates"] == fit["dates"]
                 and active == (forecasts is not None and self._day.year > self._first and fit["eligible"]),
                 "Both samples must have identical releases and eligibility")
        before = after = "abstained"
        models = None
        if forecasts is not None:
            spaced = forecasts["spaced"]
            candidate = revise(forecast, fit["score"]) if active else spaced
            models = {k: forecasts[k] for k in self._sample.names[:-1]}
            models[candidate_key] = dict(candidate, gross=spaced["gross"])
            before, after = spaced["judgment"], candidate["judgment"]
        if active and self._first_adjusted is None:
            self._first_adjusted = str(self._day)
        item = {key: control[key] for key in (
            "signal_date", "ticker", "issuer", "rank", "scheduled_end", "training_reserved",
            "status", "training_dates", "training_sales", "training_through", "annual_positive")}
        item.update(explanation, feature=float(feature),
                    models={k: _display(v) for k, v in models.items()} if models else None,
                    confirmation=_change(item["annual_positive"], before, after))
        self._remember(rank, item, models, inputs)

    def report(self):
        base = super().report()
        base["training"] = {
            "released_sales": self._fit.sales, "released_dates": self._fit.dates,
            "first_adjusted": self._first_adjusted,
            "dates_without_training_sale": base.pop("dates_without_completed_sale"),
            "awaiting_release": sum(len(batch) for _, batch in self._pending),
        }
        return base
