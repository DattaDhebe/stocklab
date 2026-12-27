"""Compare probability forecasts on the same isolated or funded sales."""

from collections import Counter
from decimal import Decimal, localcontext

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import _prediction
from .horizon_metrics import _ratio
from .horizon_recovery_metrics import _sensitivity

_NAMES = ("prior", "original", "refit", "deviation")
_TARGETS = ("sale_rise", "profit")
_STATES = ("completed", "unfilled", "skipped", "unresolved")
_CELLS = ("true_positive", "false_positive", "false_negative", "true_negative")


def _predictions(models, names=_NAMES):
    if models is None:
        return None
    _require(isinstance(models, dict) and models.keys() == set(names), "Expected matched forecasts")
    values = {k: _prediction(v) for k, v in models.items()}
    _require(all(values["refit"][0] == values[name][0] for name in names[3:]),
             "Correction changed expected gross return")
    return values


class _Classification:
    def __init__(self):
        self.counts = Counter()
        self.cash = dict.fromkeys(_CELLS, Decimal(0))
        self.squared = self.loss = Decimal(0)
        self.impossible = 0
        self.bins = [[0, Decimal(0), 0] for _ in range(5)]

    def add(self, p, observed, cash):
        positive = p >= Decimal(".5")
        cell = _CELLS[2 * (not positive) + (not observed)]
        self.counts[cell] += 1
        self.cash[cell] += cash
        self.squared += (p - int(observed)) ** 2
        bucket = self.bins[min(4, int(5 * p))]
        bucket[0] += 1
        bucket[1] += p
        bucket[2] += observed
        likelihood = p if observed else 1 - p
        if likelihood:
            with localcontext(prec=34):
                self.loss -= likelihood.ln()
        else:
            self.impossible += 1

    def report(self):
        cells = {k: self.counts[k] for k in _CELLS}
        tp, fp, fn, tn = cells.values()
        n = tp + fp + fn + tn
        recall, specificity = _ratio(tp, tp + fn), _ratio(tn, tn + fp)
        return {
            **cells, "scored": n, "correct": tp + tn, "accuracy_pct": _ratio(100 * (tp + tn), n),
            "positive_calls": tp + fp, "precision": _ratio(tp, tp + fp),
            "recall": recall, "specificity": specificity,
            "balanced_accuracy": (recall + specificity) / 2 if tp + fn and tn + fp else None,
            "net_pnl": {key: _ratio(value, 1) if cells[key] else None for key, value in self.cash.items()},
            "always_negative_accuracy_pct": _ratio(100 * (fp + tn), n), "always_negative_brier": _ratio(tp + fn, n),
            "brier": _ratio(self.squared, n), "log_loss": None if self.impossible else _ratio(self.loss, n),
            "impossible_outcomes": self.impossible,
            "calibration": [{"lower": i / 5, "upper": (i + 1) / 5, "count": size,
                             "mean_probability": _ratio(total, size), "observed_rate": _ratio(events, size)}
                            for i, (size, total, events) in enumerate(self.bins) if size],
        }


class Sample:
    """Keep incomplete sales in view without assigning them a win or a loss."""

    names = _NAMES
    candidate = "deviation"

    def __init__(self):
        self.raw = Counter()
        self.scored = Counter()
        self.adjusted = 0
        self.net = Decimal(0)
        self.targets = {k: {t: _Classification() for t in _TARGETS} for k in self.names}
        self.unknown = {k: [] for k in _TARGETS}

    @research_arithmetic()
    def add(self, models, status, rose=None, net=None, *, adjusted=False):
        paired = _predictions(models, self.names)
        _require(status in _STATES and type(adjusted) is bool and (not adjusted or paired is not None),
                 "Invalid deviation forecast status")
        if status == "completed":
            _require(type(rose) is bool and type(net) is Decimal and net.is_finite()
                     and net.adjusted() <= 308 and net.as_tuple().exponent >= -1300, "Expected settled sale")
        else:
            _require(rose is None and net is None, "No outcome available for this offer")
        self.raw[status] += 1
        if paired is None:
            return
        self.scored[status] += 1
        with localcontext(prec=3300):
            if status == "unresolved":
                for i, target in enumerate(_TARGETS, 1):
                    a, b = paired["refit"][i], paired[self.candidate][i]
                    alternatives = ((b - a) * (a + b), (b - a) * (a + b - 2))
                    self.unknown[target].append((min(alternatives), max(alternatives)))
            if status == "completed":
                self.net += net
                self.adjusted += adjusted
                for key, (_, rise, profit, _) in paired.items():
                    self.targets[key]["sale_rise"].add(rise, rose, net)
                    self.targets[key]["profit"].add(profit, net > 0, net)

    def counts(self):
        return {"offers": self.raw.total(), "raw_statuses": {k: self.raw[k] for k in _STATES},
                "abstained": self.raw.total() - self.scored.total(),
                "completed_without_model": self.raw["completed"] - self.scored["completed"],
                **{k: self.scored[k] for k in _STATES}, "adjusted": self.adjusted}

    @research_arithmetic()
    def report(self):
        n = self.scored["completed"]
        with localcontext(prec=3300):
            difference = {k: self.targets[self.candidate][k].squared - self.targets["refit"][k].squared
                          for k in _TARGETS}
            delta = {k: _sensitivity(difference[k], n, self.unknown[k]) for k in _TARGETS}
        delta["lower_profit_brier"] = difference["profit"] < 0 if self.adjusted else None
        for key in _TARGETS:
            delta["no_higher_" + key + "_brier"] = difference[key] <= 0 if self.adjusted else None
        return {**self.counts(), "net_pnl": _ratio(self.net, 1) if n else None,
                "models": {k: {name: item.report() for name, item in targets.items()}
                           for k, targets in self.targets.items()}, self.candidate + "_minus_refit": delta}


def check_vote(offer):
    models = offer.get("deviation_models")
    _require("deviation_models" in offer and type(offer.get("deviation_adjusted")) is bool
             and (models is not None or not offer["deviation_adjusted"]), "Missing deviation forecast")
    _predictions(models)
    _require(offer["deviation_adjusted"] or models is None or models["deviation"] == models["refit"],
             "Unadjusted deviation forecast must match its control")
    for name in ("original", "refit", "deviation"):
        _require(offer.get(name) == (models[name]["judgment"] if models else "abstained"),
                 "Deviation judgment differs from its forecast")


def funded_sales(offers, books):
    """After settlement, score all four models on each account's executed purchases."""
    return _match_sales(offers, books, Sample, check_vote, "deviation_models", "deviation_adjusted")


def _match_sales(offers, books, sample_type, validate, projections, active):
    results = {}
    for name in sample_type.names[2:]:
        sample, seen = sample_type(), set()
        for sale in books[name].sales:
            key = sale["signal_date"], sale["ticker"], sale["issuer"]
            offer = offers.get(key)
            _require(key not in seen and isinstance(offer, dict) and sale.get("status", "completed") == "completed"
                     and type(sale.get("rank")) is int and type(offer.get("rank")) is int
                     and 1 <= sale["rank"] == offer["rank"] <= 3
                     and (offer.get("ticker"), offer.get("issuer")) == key[1:]
                     and offer.get("original") == offer.get(name) == "kept",
                     "Funded sale lacks a unique confirmed forecast")
            validate(offer)
            seen.add(key)
            sample.add(offer[projections], "completed", sale["sale_rise"], sale["net_pnl"],
                       adjusted=offer[active])
        results[name] = sample.report()
    return results
