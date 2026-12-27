"""Compare frozen forecasts on identical sales and count missing outcomes separately."""

from collections import Counter
from decimal import Decimal, localcontext

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_comparison import _prediction
from .horizon_metrics import _number, _ratio
from .horizon_recovery_metrics import _sensitivity
from .peer_metrics import _Calls, _disposition

_MODELS = ("original", "refit", "feedback")
_TARGETS = ("sale_rise", "profit")
_STATES = ("completed", "unresolved", "unfilled", "skipped")
_COSTS = ("normal", "doubled")
_GROUPS = ("all", "annual_positive", "refit_confirmed", "feedback_confirmed")


def _paired(models):
    if models is None:
        return None
    _require(isinstance(models, dict) and models.keys() == set(_MODELS)
             and all(isinstance(row, dict) and row.keys() == {"gross", "sale_rise", "profit", "judgment"}
                     for row in models.values()), "Expected three matched positive-call estimates")
    values = {k: _prediction(v) for k, v in models.items()}
    _require(values["refit"][0] == values["feedback"][0], "Feedback cannot change projected gross")
    return values


class PairedSales:
    """Score individual matched sales only. No simulated account is inferred from the sum."""

    def __init__(self):
        self._raw, self._states = Counter(), Counter()
        self._targets = {name: {target: _Calls() for target in _TARGETS} for name in _MODELS}
        self._unknown = {k: [] for k in _TARGETS}
        self._wins = self._rises = self._adjusted = 0
        self._net = Decimal(0)

    @research_arithmetic()
    def add(self, models, status, sale_rise=None, win=None, *, adjusted=False, net_pnl=None):
        """Validate one observation, including refusals and explicit abstentions."""
        _require(status in _STATES and type(adjusted) is bool, "Invalid paired sale status")
        _require(not adjusted or models is not None, "An abstention cannot be adjusted")
        if status == "completed":
            if type(net_pnl) is not Decimal:
                net_pnl = _number(net_pnl)
            _require(type(sale_rise) is bool and net_pnl.is_finite() and net_pnl.adjusted() <= 308
                     and net_pnl.as_tuple().exponent >= -1300 and win is (net_pnl > 0),
                     "Expected consistent completed cash and classification")
        else:
            _require(sale_rise is win is net_pnl is None, "Unavailable sale carries a result")
        with localcontext(prec=3300):
            self._include(_paired(models), status, sale_rise, win, adjusted, net_pnl)

    def _include(self, paired, status, sale_rise, win, adjusted, net_pnl):
        self._raw[status] += 1
        if paired is None:
            return
        self._states[status] += 1
        if status == "unresolved":
            for i, target in enumerate(_TARGETS, 1):
                a, b = paired["refit"][i], paired["feedback"][i]
                possible = ((b - a) * (b + a), (b - a) * (b + a - 2))
                self._unknown[target].append((min(possible), max(possible)))
        if status != "completed":
            return
        self._net += net_pnl
        self._adjusted += adjusted
        self._rises += sale_rise
        self._wins += win
        for name, (_, rise, profit, _) in paired.items():
            self._targets[name]["sale_rise"].add(rise, sale_rise)
            self._targets[name]["profit"].add(profit, win)

    @research_arithmetic()
    def report(self):
        n = self._states["completed"]
        models = {}
        for name, events in self._targets.items():
            models[name] = {}
            for target, positives in zip(_TARGETS, (self._rises, self._wins), strict=True):
                models[name][target] = {
                    **events[target].report(n),
                    "always_negative_accuracy_pct": _ratio(100 * (n - positives), n),
                    "always_negative_brier": _ratio(positives, n),
                }
        before, after = self._targets["refit"], self._targets["feedback"]
        with localcontext(prec=3300):
            deltas = {k: _sensitivity(after[k].squared - before[k].squared, n, self._unknown[k]) for k in _TARGETS}
        deltas["lower_profit_brier"] = (after["profit"].squared < before["profit"].squared
                                        if self._adjusted else None)
        deltas["no_higher_sale_rise_brier"] = (after["sale_rise"].squared <= before["sale_rise"].squared
                                               if self._adjusted else None)
        return {
            "offers": self._raw.total(), "raw_statuses": {k: self._raw[k] for k in _STATES},
            "abstained": self._raw.total() - self._states.total(),
            "completed_without_model": self._raw["completed"] - n,
            **{k: self._states[k] for k in _STATES}, "adjusted": self._adjusted,
            "wins": self._wins, "sale_rises": self._rises, "net_pnl": _ratio(self._net, 1) if n else None,
            "models": models, "feedback_minus_refit": deltas,
        }


class _Period:
    def __init__(self):
        self.mature = self.interrupted = 0
        self.costs = {cost: {k: PairedSales() for k in _GROUPS} for cost in _COSTS}

    def include(self, paired, groups, results, adjusted, interrupted):
        self.mature += 1
        self.interrupted += interrupted
        for cost, (status, sale) in results.items():
            gross, _, net = sale or (None, None, None)
            for group in groups:
                self.costs[cost][group]._include(paired, status, gross > 0 if sale else None,
                                                 net > 0 if sale else None, adjusted, net)

    def report(self):
        return {"mature": self.mature, "interrupted": self.interrupted,
                **{cost: {k: sample.report() for k, sample in groups.items()} for cost, groups in self.costs.items()}}


class Comparison:
    """Use signal years fixed from the first scheduled date, even when a later year is missing."""

    def __init__(self):
        self._all, self._main, self._follow = _Period(), _Period(), _Period()
        self._years = {}

    @research_arithmetic()
    def add(self, year, warmup, models, adjusted, outcomes, interrupted):
        paired = _paired(models)
        results = {k: _disposition(outcomes[k]) for k in _COSTS}
        groups = ["all"]
        if paired and paired["original"][3]:
            groups.append("annual_positive")
            for name in ("refit", "feedback"):
                if paired[name][3]:
                    groups.append(name + "_confirmed")
        if year not in self._years:
            self._years[year] = _Period()
        periods = [self._all, self._years[year]]
        if year - warmup in (1, 2):
            periods.append(self._main)
        elif year - warmup == 3:
            periods.append(self._follow)
        with localcontext(prec=3300):
            for period in periods:
                period.include(paired, groups, results, adjusted, interrupted)

    def report(self):
        return {**self._all.report(), "main": self._main.report(), "follow_up": self._follow.report(),
                "by_signal_year": {str(y): period.report() for y, period in self._years.items()}}
