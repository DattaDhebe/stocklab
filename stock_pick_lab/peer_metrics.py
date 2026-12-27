"""Matched probability and admission comparisons on independent historical sales."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from itertools import combinations

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import _Economics, _Event, _outcome, _prediction
from .horizon_metrics import _ratio
from .peer_learning import Decision

_MODELS = ("original", "market", "peers")
_COSTS = ("normal", "doubled")
_STATUSES = ("completed", "unresolved", "skipped", "unfilled")


@dataclass
class _Calls(_Event):
    calls: int = 0
    hits: int = 0

    def add(self, probability, observed):
        super().add(probability, observed)
        if probability >= Decimal(".5"):
            self.calls += 1
            self.hits += observed

    def report(self, n):
        return {**super().report(n), "positive_calls": self.calls, "correct_positive_calls": self.hits,
                "precision": _ratio(self.hits, self.calls)}


@dataclass
class _Scored:
    sale_rise: _Calls = field(default_factory=_Calls)
    profit: _Calls = field(default_factory=_Calls)
    kept: _Economics = field(default_factory=_Economics)

    def report(self, n):
        return {"sale_rise": self.sale_rise.report(n), "profit": self.profit.report(n),
                "kept": self.kept.report()}


@dataclass
class _Pair:
    added: _Economics = field(default_factory=_Economics)
    removed: _Economics = field(default_factory=_Economics)
    shared: int = 0
    none: int = 0

    def add(self, before, after, change, pnl):
        if before != after:
            (self.added if after else self.removed).add(change, pnl)
        elif after:
            self.shared += 1
        else:
            self.none += 1

    def report(self, n, before, after):
        return {
            "paired": n,
            "sale_rise_brier_change": _ratio(after.sale_rise.squared - before.sale_rise.squared, n),
            "profit_brier_change": _ratio(after.profit.squared - before.profit.squared, n),
            "added": self.added.report(), "removed": self.removed.report(),
            "shared": self.shared, "none": self.none,
        }


class _Matched:
    """All model and pair statistics in this sample share the same sales."""

    def __init__(self, names=_MODELS):
        self.n = 0
        self.models = {name: _Scored() for name in names}
        self.pairs = {pair: _Pair() for pair in combinations(names, 2)}

    def add(self, models, sale):
        gross, change, pnl = sale
        self.n += 1
        for name, model in self.models.items():
            _, rise, profit, kept = models[name]
            model.sale_rise.add(rise, gross > 0)
            model.profit.add(profit, pnl > 0)
            if kept:
                model.kept.add(change, pnl)
        for (before, after), pair in self.pairs.items():
            pair.add(models[before][3], models[after][3], change, pnl)

    def report(self):
        pairs = {f"{new}_minus_{old}": pair.report(self.n, self.models[old], self.models[new])
                 for (old, new), pair in self.pairs.items()}
        return {"completed": self.n, "models": {k: v.report(self.n) for k, v in self.models.items()}, **pairs}


class _Cost:
    def __init__(self):
        self.raw = Counter()
        self.eligible = Counter()
        self.all, self.after = _Matched(), _Matched()
        self.market, self.peers = _Matched(_MODELS[:2]), _Matched()

    def add(self, decision, models, status, sale):
        self.raw[status] += 1
        if models is None:
            return
        self.eligible[status] += 1
        if sale is None:
            return
        self.all.add(models, sale)
        if not decision.warmup:
            self.after.add(models, sale)
        if decision.market["status"] == "adjusted":
            self.market.add(models, sale)
        if decision.peers["status"] == "adjusted":
            self.peers.add(models, sale)

    def report(self):
        return {
            "raw_statuses": {k: self.raw[k] for k in _STATUSES},
            **{k: self.eligible[k] for k in _STATUSES if k != "completed"},
            **self.all.report(), "after_warmup": self.after.report(),
            "adjusted_only": {"market": self.market.report(), "peers": self.peers.report()},
        }


class _Period:
    def __init__(self):
        self.mature = self.warmup = self.excluded = self.abstained = 0
        self.missing_market = self.missing_peer = 0
        self.costs = {k: _Cost() for k in _COSTS}

    def add(self, decision, models, complete, outcomes):
        self.mature += 1
        self.warmup += decision.warmup
        self.missing_market += decision.market_feature is None
        self.missing_peer += decision.market_feature is not None and decision.peer_feature is None
        # Coverage and abstention exclusions are disjoint. Raw dispositions
        # remain visible even when a price path was incomplete after a sale.
        self.excluded += not complete
        self.abstained += complete and models is None
        for cost, (status, sale) in outcomes.items():
            self.costs[cost].add(decision, models if complete else None, status, sale)

    def report(self):
        return {
            "mature": self.mature, "warmup": self.warmup, "excluded_coverage": self.excluded,
            "abstained": self.abstained, "missing_market": self.missing_market, "missing_peer": self.missing_peer,
            **{k: v.report() for k, v in self.costs.items()},
        }


def _disposition(sale):
    _require(isinstance(sale, dict) and sale.get("status") in _STATUSES, "Missing original sale status")
    if sale["status"] == "completed":
        return "completed", _outcome(sale)
    _require(all(sale.get(k) is None for k in ("net_pnl", "net_return", "gross_return", "sale_rise", "win")),
             "Unexpected outcome without a completed sale")
    return sale["status"], None


def _forecasts(decision):
    _require(isinstance(decision, Decision) and type(decision.day) is date and type(decision.warmup) is bool
             and all(isinstance(fit, dict) and "status" in fit for fit in (decision.market, decision.peers)),
             "Expected a dated momentum decision")
    if decision.models is None:
        _require(decision.market["status"] == decision.peers["status"] == "abstained",
                 "Missing projections without a declared abstention")
        return None
    _require(isinstance(decision.models, dict) and set(decision.models) == set(_MODELS),
             "Expected all three matched forecasts")
    models = {k: _prediction(v) for k, v in decision.models.items()}
    _require(len({m[0] for m in models.values()}) == 1, "Momentum corrections must preserve gross returns")
    for name, prior, detail in (("market", "original", decision.market), ("peers", "market", decision.peers)):
        if detail["status"] == "adjusted":
            _require(not decision.warmup and decision.market_feature is not None
                     and (name == "market" or decision.peer_feature is not None),
                     "An adjusted projection requires usable history after warmup")
        else:
            _require(detail["status"] in ("warmup_year", "missing_market", "missing_peer", "insufficient_history")
                     and decision.models[name] == decision.models[prior],
                     "A fallback must retain its preceding forecast")
    return models


class PeerComparison:
    """Compare original, market and peer forecasts separately for each original cost case."""

    def __init__(self):
        self._overall = _Period()
        self._years = {}

    @research_arithmetic()
    def add(self, decision: Decision, original: dict):
        """Validate both cost cases before committing the row to any sample."""
        models = _forecasts(decision)
        _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
                 and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
        outcomes = {k: _disposition(original.get(k)) for k in _COSTS}
        year = str(decision.day.year)
        if year not in self._years:
            self._years[year] = _Period()
        # Keep squared errors with up to 1300 fractional input digits until
        # the two matched sums can be subtracted before display rounding.
        with localcontext(prec=3300):
            for group in (self._overall, self._years[year]):
                group.add(decision, models, original["coverage"]["complete"], outcomes)

    @research_arithmetic()
    def report(self) -> dict:
        with localcontext(prec=3300):
            return {**self._overall.report(), "by_signal_year": {k: v.report() for k, v in self._years.items()}}
