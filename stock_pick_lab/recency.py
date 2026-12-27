"""Historical test of declining date weights on the original spaced training sample."""

from .deviation_metrics import Sample, _match_sales, _predictions
from .evidence import _require
from .forecast_deviation import _MatchedStudy
from .horizon_learning import revise
from .horizon_walk import _display
from .positive_feedback import _change
from .recency_fit import RecentSales
from .spacing_metrics import check_vote as check_spacing


class RecencySample(Sample):
    names = ("prior", "original", "spaced", "recent")
    control = "spaced"
    candidate = "recent"


def check_vote(offer):
    """Validate the control, activation and exact forecasts before reserving or scoring."""
    check_spacing(offer)
    models, control = offer.get("recency_models"), offer["spacing_models"]
    _require("recency_models" in offer and (models is None) == (control is None),
             "Missing paired recency forecasts")
    _predictions(models, RecencySample.names)
    if models:
        _require(all(models[k] == control[k] for k in RecencySample.names[:-1])
                 and (offer["spacing_active"] or models["recent"] == control["spaced"]),
                 "Recency changed its control or activated too soon")
    _require(offer.get("recent") == (models["recent"]["judgment"] if models else "abstained"),
             "Recency judgment differs from its forecast")


def funded_sales(offers, books):
    return _match_sales(offers, books, RecencySample, check_vote, "recency_models", "spacing_active")


class RecencyStudy(_MatchedStudy):
    def __init__(self, limit, first_year):
        super().__init__(limit, first_year, RecentSales(), RecencySample, "release-weighted-probabilities-v1")
        self._first_adjusted = None

    def _release(self, end, batch):
        self._fit.add_batch(end, batch)

    def _training_inputs(self, inputs, base, normal):
        return (inputs,)

    def project(self, control, forecasts, feature, forecast):
        """Use the same issuer reservations, including repeats that must still be evaluated."""
        rank = control["rank"]
        fit = self._fit.predict(self._day, feature)
        active = control["status"] == "adjusted"
        _require(self._day.isoformat() == control["signal_date"]
                 and control["training_through"] == (str(self._through) if self._through else None)
                 and control["training_sales"] == fit["sales"] and control["training_dates"] == fit["dates"]
                 and active == (forecasts is not None and self._day.year > self._first and fit["eligible"]),
                 "Recency and spaced samples must have identical releases and eligibility")
        before = after = "abstained"
        models = None
        if forecasts is not None:
            spaced = forecasts["spaced"]
            candidate = revise(forecast, fit["score"]) if active else spaced
            models = {k: forecasts[k] for k in RecencySample.names[:-1]}
            models["recent"] = dict(candidate, gross=spaced["gross"])
            before, after = spaced["judgment"], candidate["judgment"]
        if active and self._first_adjusted is None:
            self._first_adjusted = str(self._day)
        item = {key: control[key] for key in (
            "signal_date", "ticker", "issuer", "rank", "scheduled_end", "training_reserved",
            "status", "training_dates", "training_sales", "training_through", "annual_positive")}
        item.update(effective_dates=fit["effective_dates"], feature=float(feature),
                    models={k: _display(v) for k, v in models.items()} if models else None,
                    confirmation=_change(item["annual_positive"], before, after))
        self._remember(rank, item, models, feature)

    def funding(self, rank):
        models = self._offers[rank][1]
        return {"recency_models": models, "recent": models["recent"]["judgment"] if models else "abstained"}

    def report(self):
        base = super().report()
        base["half_life_days"] = 365
        base["training"] = {
            "released_sales": self._fit.sales, "released_dates": self._fit.dates,
            "effective_dates": self._fit.effective_dates, "first_adjusted": self._first_adjusted,
            "dates_without_training_sale": base.pop("dates_without_completed_sale"),
            "awaiting_release": sum(len(batch) for _, batch in self._pending),
        }
        return base
