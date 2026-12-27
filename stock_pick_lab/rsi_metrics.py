"""Historical comparisons on paired sales from frozen, ranked offers."""

from collections import Counter, deque
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import _Economics, _Model, _prediction
from .horizon_learning import revise
from .horizon_metrics import _ratio
from .horizon_recovery_metrics import _sensitivity
from .horizon_walk import _display
from .peer_metrics import _Calls, _disposition
from .rsi_momentum import RsiFit
from .validation import _digest

_COSTS = ("normal", "doubled")
_MODELS = ("prior", "original", "refit", "rsi")
_EVENTS = ("sale_rise", "profit")
_CONFIRMATIONS = ("added", "removed", "retained", "both_vetoed", "original_rejection")


def _change(models):
    if not models or models["original"]["judgment"] != "kept":
        return "original_rejection"
    old = models["refit"]["judgment"] == "kept"
    new = models["rsi"]["judgment"] == "kept"
    if old:
        return "retained" if new else "removed"
    return "added" if new else "both_vetoed"


class _Sample:
    def __init__(self):
        self.raw, self.states = Counter(), Counter()
        self.adjusted = self.wins = self.rises = 0
        self.models = {name: _Model(sale_rise=_Calls(), profit=_Calls()) for name in _MODELS}
        self.changes = {k: _Economics() for k in _CONFIRMATIONS}
        self.unknown = {k: [] for k in _EVENTS}

    def add(self, predictions, adjusted, change, status, sale):
        self.raw[status] += 1
        if predictions is None:
            return
        self.states[status] += 1
        if status == "unresolved":
            for i, target in enumerate(_EVENTS, 1):
                a, b = predictions["refit"][i], predictions["rsi"][i]
                possible = ((b - a) * (a + b), (b - a) * (a + b - 2))
                self.unknown[target].append((min(possible), max(possible)))
        if sale is None:
            return
        gross, net, pnl = sale
        self.adjusted += adjusted
        self.rises += gross > 0
        self.wins += pnl > 0
        self.changes[change].add(net, pnl)
        for name, model in self.models.items():
            estimate, rise, profit, kept = predictions[name]
            error = 100 * (estimate - gross)
            model.bias += error
            model.squared += error * error
            _require(isfinite(float(model.squared)), "Gross error outside numeric range")
            model.sale_rise.add(rise, gross > 0)
            model.profit.add(profit, pnl > 0)
            if kept:
                model.kept.add(net, pnl)

    def report(self):
        n = self.states["completed"]
        before, after = self.models["refit"], self.models["rsi"]
        paired = {"gross_mse_change_pp2": _ratio(after.squared - before.squared, n)}
        for target in _EVENTS:
            change = getattr(after, target).squared - getattr(before, target).squared
            paired[target] = _sensitivity(change, n, self.unknown[target])
        # Keep these descriptive and separate. Equal fallbacks alone give no
        # information about the extra slope, even with a large warm-up sample.
        paired["lower_profit_brier"] = (after.profit.squared < before.profit.squared if self.adjusted else None)
        paired["no_higher_sale_rise_brier"] = (after.sale_rise.squared <= before.sale_rise.squared
                                               if self.adjusted else None)
        statuses = ("completed", "unresolved", "unfilled", "skipped")
        return {
            "raw_statuses": {k: self.raw[k] for k in statuses},
            "abstained": self.raw.total() - self.states.total(),
            **{k: self.states[k] for k in statuses}, "adjusted": self.adjusted,
            "wins": self.wins, "sale_rises": self.rises,
            "no_rise_accuracy_pct": _ratio(100 * (n - self.rises), n),
            "no_profit_accuracy_pct": _ratio(100 * (n - self.wins), n),
            "models": {k: model.report(n) for k, model in self.models.items()},
            "rsi_minus_refit": paired,
            "confirmation_changes": {k: group.report() for k, group in self.changes.items()},
        }


class _Period:
    def __init__(self):
        self.mature = self.interrupted = 0
        self.costs = {k: _Sample() for k in _COSTS}

    def add(self, predictions, adjusted, change, interrupted, results):
        self.mature += 1
        self.interrupted += interrupted
        for cost, result in results.items():
            self.costs[cost].add(predictions, adjusted, change, *result)

    def report(self):
        return {"mature": self.mature, "interrupted": self.interrupted,
                **{k: v.report() for k, v in self.costs.items()}}


class Momentum:
    """One extra score slope. The recovery walk owns releases for both models."""

    def __init__(self, limit):
        self.fit = RsiFit()
        self._features, self._states, self._changes = Counter(), Counter(), Counter()
        self._day = self._warmup = None
        self._projections = {}
        self._details = deque(maxlen=limit)
        self._ids = []
        self._overall, self._main, self._follow = _Period(), _Period(), _Period()
        self._years = {}

    def begin(self, day):
        self._day = day
        if self._warmup is None:
            self._warmup = day.year
        self._projections.clear()

    def project(self, rank, row, forecast, refit, indicator):
        _require(refit.day == self._day and rank not in self._projections and
                 (refit.sales, refit.dates) == (self.fit.sales, self.fit.dates)
                 and (refit.through is None or refit.through < self._day), "RSI fit and score release differ")
        _require(indicator["change"] is not None, "Ranked history is missing RSI observations")
        z = Decimal(str(indicator["change"]))
        models = None
        if refit.models:
            updated = refit.models["original"]
            if refit.status == "adjusted":
                updated = revise(forecast, self.fit.adjust(refit.feature, z))
            models = {"prior": refit.models["prior"], "original": refit.models["original"],
                      "refit": refit.models["score"], "rsi": updated}
        change = _change(models)
        item = {
            "signal_date": self._day.isoformat(), "rank": rank, "ticker": row["ticker"], "issuer": row["issuer"],
            "status": refit.status, "training_sales": refit.sales, "training_dates": refit.dates,
            "training_through": refit.through.isoformat() if refit.through else None,
            "score_feature": float(refit.feature), "indicator": indicator, "confirmation": change,
            "models": {k: _display(v) for k, v in models.items()} if models else None,
        }
        self._projections[rank] = item, models, z
        self._features[indicator["status"]] += 1
        self._states[refit.status] += 1
        self._changes[change] += 1
        self._ids.append(_digest(item))

    def judgment(self, rank):
        models = self._projections[rank][1]
        return models["rsi"]["judgment"] if models else "abstained"

    @research_arithmetic()
    def observe(self, rank, end, outcomes, interrupted):
        """Score each cost independently, then return the feature to the shared training queue."""
        item, models, z = self._projections[rank]
        estimates = {k: _prediction(v) for k, v in models.items()} if models else None
        results = {k: _disposition(outcomes[k]) for k in _COSTS}
        year = str(self._day.year)
        if year not in self._years:
            self._years[year] = _Period()
        groups = [self._overall, self._years[year]]
        if self._day.year - self._warmup in (1, 2):
            groups.append(self._main)
        elif self._day.year - self._warmup == 3:
            groups.append(self._follow)
        with localcontext(prec=3300):
            for sample in groups:
                sample.add(estimates, item["status"] == "adjusted", item["confirmation"], interrupted, results)
        self._details.append({**item, "end_date": end.isoformat(), "interrupted": interrupted,
                              "statuses": {k: result[0] for k, result in results.items()}})
        return z

    @research_arithmetic()
    def report(self):
        with localcontext(prec=3300):
            comparison = {
                **self._overall.report(), "main": self._main.report(), "follow_up": self._follow.report(),
                "by_signal_year": {k: v.report() for k, v in self._years.items()},
            }
        warm = self._warmup
        return {
            "method": "recovered-score-rsi-v1", "warmup_year": warm,
            "main_years": [warm + 1, warm + 2] if warm else [], "follow_up_year": warm + 3 if warm else None,
            "minimum_sales": 300, "minimum_dates": 120, "penalty_intercept": 120, "penalty_per_slope": 25,
            "released_sales": self.fit.sales, "released_dates": self.fit.dates,
            "projected": self._states.total(), "states": dict(self._states),
            "feature_counts": {k: self._features[k] for k in ("rising", "fading", "unchanged", "flat")},
            "confirmation_changes": {k: self._changes[k] for k in _CONFIRMATIONS},
            "comparison": comparison, "projection_digest": _digest(self._ids),
            "last_projections": [v[0] for v in self._projections.values()][:self._details.maxlen],
            "details": list(self._details), "details_omitted": self._overall.mature - len(self._details),
            "automatic_promotion": False, "verified_accuracy": False, "verified_forward": False,
        }
