"""Historical test of declining date weights on the original spaced training sample."""

from .deviation_metrics import Sample, _match_sales
from .recency_fit import RecentSales
from .spaced_alternative import SpacedAlternative, validate_pair


class RecencySample(Sample):
    names = ("prior", "original", "spaced", "recent")
    control = "spaced"
    candidate = "recent"


def check_vote(offer):
    """Validate the control, activation and exact forecasts before reserving or scoring."""
    validate_pair(offer, RecencySample, "recency_models")


def funded_sales(offers, books):
    return _match_sales(offers, books, RecencySample, check_vote, "recency_models", "spacing_active")


class RecencyStudy(SpacedAlternative):
    def __init__(self, limit, first_year):
        super().__init__(limit, first_year, RecentSales(), RecencySample, "release-weighted-probabilities-v1")

    def estimate(self, feature):
        fit = self._fit.predict(self._day, feature)
        return fit, {"effective_dates": fit["effective_dates"]}, (feature,)

    def funding(self, rank):
        models = self._offers[rank][1]
        return {"recency_models": models, "recent": models["recent"]["judgment"] if models else "abstained"}

    def report(self):
        base = super().report()
        base["half_life_days"] = 365
        base["training"]["effective_dates"] = self._fit.effective_dates
        return base
