"""Previous-session equity participation as a single extra forecast input."""

from collections import Counter, deque
from copy import deepcopy
from datetime import date
from hashlib import sha256

from .breadth_fit import BreadthFit
from .breadth_input import breadth_input, feature
from .deviation_metrics import Sample, _match_sales
from .evidence import _require
from .forecast_deviation import _samples
from .spaced_alternative import SpacedAlternative, validate_pair
from .validation import _encode

METHOD = "spaced-prior-breadth-v1"


class BreadthHistory:
    """Bind every elapsed signal to one observation, including empty or missed shortlists."""

    def __init__(self, limit):
        self._last = None
        self._digest = sha256(METHOD.encode())
        self._details = deque(maxlen=limit)
        self._dates = 0

    def record(self, view):
        _require(self._last is None or self._last < view.as_of, "Expected chronological breadth signals")
        row = breadth_input(view)
        self._last = view.as_of
        self._digest.update(_encode(row) + b"\n")
        self._details.append(row)
        self._dates += 1
        return row

    def report(self):
        return {"method": METHOD, "signal_dates": self._dates, "digest": self._digest.hexdigest(),
                "details": deepcopy(list(self._details)), "omitted": self._dates - len(self._details)}


class BreadthSample(Sample):
    names = ("prior", "original", "spaced", "breadth")
    control = "spaced"
    candidate = "breadth"


def check_vote(offer, expected=None):
    validate_pair(offer, BreadthSample, "breadth_models")
    digest = offer.get("breadth_digest")
    _require(type(digest) is str and len(digest) == 64 and (expected is None or digest == expected),
             "Mismatch between the funded forecast and its prior breadth evidence")


def funded_sales(offers, books):
    return _match_sales(offers, books, BreadthSample, check_vote, "breadth_models", "spacing_active")


def order_path(offers, book, order, costs):
    """Match confirmations to their isolated outcomes only after the order ledger closes."""
    statuses = Counter()
    annual = cleared = 0
    for key, (status, reason, rank) in book.trail.items():
        row = offers.get(key)
        _require(row and row["rank"] == rank, "Missing breadth order forecast")
        veto = book.veto(row, date.fromisoformat(key[0]))
        if veto:
            _require((status, reason) == ("skipped", veto), "Unexpected order despite forecast veto")
        if veto == "issuer_notice":
            continue
        cleared += 1
        if veto == "original_rejection":
            continue
        annual += 1
        if not veto:
            isolated = row["isolated"]
            statuses[isolated[costs]["status"] if isolated is not None else "pending"] += 1
    considered = order["considered"]
    confirmed = statuses.total()
    reasons = order["reasons"]
    _require(order["reconciled"] and len(book.trail) == considered
             and cleared == considered - reasons.get("issuer_notice", 0)
             and annual == cleared - reasons.get("original_rejection", 0)
             and confirmed == annual - reasons.get(book.confirmation + "_veto", 0)
             and confirmed >= order["proposed"] >= order["reserved"] + order["cost_hurdle"],
             "Unreconciled breadth order counts")
    return {"considered": considered, "after_notices": cleared, "annual_positive": annual,
            "confirmed": confirmed, "sized": order["proposed"], "failed_cost_test": order["cost_hurdle"],
            "reserved": order["reserved"], "opened": order["opening"]["filled"],
            "funded_sales": order["completed"], "halted": book.halt is not None,
            "isolated": {k: statuses[k] for k in ("completed", "unfilled", "skipped", "unresolved", "pending")}}


class BreadthStudy(SpacedAlternative):
    def __init__(self, limit, first_year):
        super().__init__(limit, first_year, BreadthFit(), BreadthSample, METHOD)
        self._annual = {}

    def begin(self, day, row):
        value = feature(row)
        _require(type(day) is date and row["signal_date"] == str(day), "Stale prior breadth signal")
        super().begin(day)
        if day.year not in self._annual:
            self._annual[day.year] = _samples(BreadthSample)
        self._gap = value
        self._context = {"breadth_digest": row["digest"], "prior_session": row["as_of"],
                         "gap_pp": row["gap_pp"], "breadth_feature": row["feature"]}

    def estimate(self, feature):
        inputs = feature, self._gap
        return self._fit.predict(self._day, *inputs), self._context, inputs

    def funding(self, rank):
        item, models, _ = self._offers[rank]
        return {"breadth_digest": item["breadth_digest"], "breadth_models": models, "isolated": None,
                "breadth": models["breadth"]["judgment"] if models else "abstained"}

    def observe(self, rank, end, outcomes, interrupted):
        results = super().observe(rank, end, outcomes, interrupted)
        item, models, _ = self._offers[rank]
        for cost, (status, sale) in results.items():
            rose, net = (sale[0] > 0, sale[2]) if sale else (None, None)
            for group, sample in self._annual[self._day.year][cost].items():
                if group == "all" or item["annual_positive"]:
                    sample.add(models, status, rose, net, adjusted=item["status"] == "adjusted")

    def report(self):
        report = super().report()
        report["comparison"]["by_signal_year"] = {
            str(year): {cost: {group: sample.report() for group, sample in groups.items()}
                        for cost, groups in costs.items()} for year, costs in self._annual.items()}
        return report
