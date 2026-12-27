"""Historical check of forecast errors against the distance from each training prior."""

from collections import Counter, deque
from datetime import date
from decimal import localcontext

from .arithmetic import research_arithmetic
from .deviation_fit import DeviationFit, features
from .deviation_metrics import Sample
from .evidence import _require
from .horizon_learning import revise
from .horizon_walk import _display
from .peer_metrics import _disposition
from .positive_feedback import _change
from .validation import _digest

_COSTS = ("normal", "doubled")
_GROUPS = ("all", "annual_positive")


def _samples(factory):
    return {cost: {k: factory() for k in _GROUPS} for cost in _COSTS}


class _MatchedStudy:
    """Release batches before each decision and score the same offers under every model."""

    def __init__(self, limit, first_year, fit, sample, method):
        self._fit, self._method = fit, method
        self._first = first_year
        self._pending = deque()
        self._day = self._through = self._end = None
        self._offers = {}
        self._seen = set()
        self._details = deque(maxlen=limit)
        self._states, self._changes = Counter(), Counter()
        self._ids = []
        self._periods = {k: _samples(sample) for k in ("overall", "main", "follow_up")}
        self._years = {}
        self._dates = self._labeled = 0
        self._known = False

    def begin(self, day):
        _require(type(day) is date and (self._day is None or self._day < day), "Expected increasing signal dates")
        if self._first is None:
            self._first = day.year
        self._day = day
        self._dates += 1
        self._known = False
        self._offers.clear()
        self._seen.clear()
        if day.year not in self._years:
            self._years[day.year] = {k: Counter() for k in _GROUPS}
        while self._pending and self._pending[0][0] < day:
            self._through, batch = self._pending.popleft()
            self._release(self._through, batch)

    def _release(self, end, batch):
        self._fit.add_batch(batch)

    def _remember(self, rank, item, models, inputs):
        self._offers[rank] = item, models, inputs
        self._states[item["status"]] += 1
        self._changes[item["confirmation"]] += 1
        self._ids.append(_digest(item))

    def _training_inputs(self, inputs, base, normal):
        return inputs

    @research_arithmetic()
    def observe(self, rank, end, outcomes, interrupted):
        _require(rank in self._offers and rank not in self._seen and type(end) is date and end > self._day
                 and (self._end is None or (end == self._end if self._seen else end > self._end)),
                 "Each rank requires one outcome on its original common terminal date")
        item, models, inputs = self._offers[rank]
        _require("scheduled_end" not in item or item["scheduled_end"] == str(end),
                 "Outcome must match its scheduled training deadline")
        results = {k: _disposition(outcomes[k]) for k in _COSTS}
        adjusted = item["status"] == "adjusted"
        self._end = end
        self._seen.add(rank)
        periods = ["overall"]
        if self._day.year - self._first in (1, 2):
            periods.append("main")
        elif self._day.year == self._first + 3:
            periods.append("follow_up")
        for cost, (status, sale) in results.items():
            rose, net = (sale[0] > 0, sale[2]) if sale else (None, None)
            for group in _GROUPS if item["annual_positive"] else ("all",):
                for period in periods:
                    self._periods[period][cost][group].add(models, status, rose, net, adjusted=adjusted)
                if cost == "normal" and models:
                    counts = self._years[self._day.year][group]
                    counts[status] += 1
                    counts["adjusted"] += int(adjusted and sale is not None)
        self._details.append({**item, "end_date": str(end), "interrupted": interrupted,
                              "statuses": {k: result[0] for k, result in results.items()}})
        normal = results["normal"][1]
        if normal is not None and models and item.get("training_reserved", True):
            if not self._known:
                self._labeled += 1
                self._known = True
                self._pending.append((end, []))
            # Never use a corrected score, stress fill or shared account to generate training errors.
            with localcontext(prec=1600):
                base = models["original"]
                self._pending[-1][1].append((*self._training_inputs(inputs, base, normal),
                                            int(normal[0] > 0) - base["sale_rise"],
                                            int(normal[2] > 0) - base["profit"]))
        return results

    def report(self):
        comparison = {
            period: {cost: {group: sample.report() for group, sample in arms.items()} for cost, arms in costs.items()}
            for period, costs in self._periods.items()
        }
        comparison["by_signal_year"] = {
            str(year): {"normal": {group: {key: counts[key] for key in
                                           ("completed", "adjusted", "unfilled", "skipped", "unresolved")}
                                   for group, counts in groups.items()}} for year, groups in self._years.items()
        }
        return {
            "method": self._method, "warmup_year": self._first,
            "main_years": [self._first + 1, self._first + 2], "follow_up_year": self._first + 3,
            "minimum_sales": 300, "minimum_dates": 120, "signal_dates": self._dates,
            "dates_without_completed_sale": self._dates - self._labeled, "states": dict(self._states),
            "confirmation_changes": dict(self._changes), "comparison": comparison,
            "projection_digest": _digest(self._ids), "details": list(self._details),
            "details_omitted": comparison["overall"]["normal"]["all"]["offers"] - len(self._details),
            "last_projections": [item for item, _, _ in self._offers.values()][:self._details.maxlen],
            "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        }


class ForecastDeviation(_MatchedStudy):
    """Keep one independent fit per horizon. Only the original normal-cost sales train it."""

    def __init__(self, limit, first_year):
        super().__init__(limit, first_year, DeviationFit(), Sample, "prior-deviation-v1")

    @research_arithmetic()
    def project(self, rank, row, forecast, refit):
        _require(self._day == refit.day and type(rank) is int and 1 <= rank <= 3
                 and not self._seen and rank not in self._offers,
                 "Project each original rank once before observing this date")
        _require((refit.through, refit.sales, refit.dates) == (self._through, self._fit.sales, self._fit.dates),
                 "The two corrections must use identical released cohorts")
        status = refit.status
        positive = forecast["judgment"] == "kept"
        models = coefficients = inputs = None
        before = after = "abstained"
        if refit.models:
            original, prior, score = (refit.models[name] for name in ("original", "prior", "score"))
            _require(original["judgment"] == forecast["judgment"], "Original confirmation changed")
            inputs = features(refit.feature, original, prior)
            fit = self._fit.predict(*inputs)
            eligible = self._day.year > self._first and fit["eligible"]
            _require(eligible == (status == "adjusted"), "Unmatched eligibility for forecast comparison")
            candidate = score
            if eligible:
                coefficients = {k: list(map(float, values)) for k, values in self._fit.coefficients().items()}
                candidate = revise(forecast, fit["adjustments"])
                candidate["gross"] = score["gross"]
            models = {"prior": prior, "original": original, "refit": score, "deviation": candidate}
            before, after = score["judgment"], candidate["judgment"]
        else:
            _require(status == forecast["judgment"] == "abstained", "Expected explicit abstention")
        change = _change(positive, before, after)
        item = {
            "signal_date": str(self._day), "ticker": row["ticker"], "issuer": row["issuer"], "rank": rank,
            "status": status, "training_sales": self._fit.sales, "training_dates": self._fit.dates,
            "training_through": str(self._through) if self._through else None,
            "features": list(map(float, inputs)) if inputs else None, "coefficients": coefficients,
            "models": {k: _display(v) for k, v in models.items()} if models else None,
            "annual_positive": positive, "confirmation": change,
        }
        self._remember(rank, item, models, inputs)

    def funding(self, rank):
        item, models, _ = self._offers[rank]
        return {"deviation": models["deviation"]["judgment"] if models else "abstained",
                "deviation_adjusted": item["status"] == "adjusted", "deviation_models": models}
