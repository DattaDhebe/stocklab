"""Match original, delayed and spaced predictions to each account's own purchases."""

from .deviation_metrics import Sample, _match_sales, _predictions
from .evidence import _require


class SpacingSample(Sample):
    names = ("prior", "original", "refit", "delayed", "spaced")
    candidate = "spaced"


def check_vote(offer):
    models = offer.get("spacing_models")
    active, baseline = offer.get("spacing_active"), offer.get("refit_active")
    _require("spacing_models" in offer and type(active) is type(baseline) is bool
             and (not active or baseline) and (models is not None or not baseline),
             "Invalid training spacing activation")
    _predictions(models, SpacingSample.names)
    if models:
        annual = dict(models["original"], gross=models["refit"]["gross"])
        _require(baseline or models["refit"] == models["original"], "Changed inactive refit")
        _require(models["delayed"] == (models["refit"] if active else annual),
                 "Delayed control differs from the scheduled forecast")
        _require(active or models["spaced"] == annual, "Changed inactive spaced forecast")
    for name in SpacingSample.names[1:]:
        _require(offer.get(name) == (models[name]["judgment"] if models else "abstained"),
                 "Training spacing judgment differs from its forecast")


def funded_sales(offers, books):
    return _match_sales(offers, books, SpacingSample, check_vote, "spacing_models", "spacing_active")
