"""Paired historical exit alternatives, estimated only from previously elapsed windows."""

from collections import Counter, deque
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from typing import NamedTuple

from .arithmetic import research_arithmetic
from .cash_fit import Ridge
from .cash_reservations import _LENGTH
from .economics import _decimal, _mature_sessions
from .evidence import _require
from .horizon_position import HorizonPosition
from .sale_integrity import verify_funded
from .validation import _digest, paired_uncertainty

_MODELS = ("ordinary", "downside", "distance", "distance_downside")
_RULES = ("original", "all", "weak", *_MODELS)
_ZERO = Decimal(0)
_ONE = Decimal(1)


def _number(value):
    return Decimal(value.numerator) / value.denominator


@research_arithmetic()
def observe(position):
    """Read the five archived closes in the units of the fifth session."""
    lot = position._lot
    if (position._done or position._index != 5 or not lot.shares or lot.result["target_trigger_day"]
            or len(position._review_bars) != 5):
        return None
    bars = position._review_bars
    if bars[-1].volume <= 0 or bars[-1].low == bars[-1].high:
        return None
    entry = _number(lot.entry_open) * (1 + lot.terms.slip)
    anchor = _number(lot.price)
    prices = []
    actions = {x["date"]: x for x in lot.adjustment_trace}
    for bar in bars:
        change = actions.get(str(bar.date))
        if change and prices:
            ratio = (Decimal(change["numerator"]) / change["denominator"]
                     if change["kind"] == "split" else _ONE)
            amount = _decimal(change.get("amount", 0))
            entry, anchor = entry / ratio - amount, anchor / ratio - amount
            prices = [(c / ratio - amount, h / ratio - amount, lo / ratio - amount, v * ratio)
                      for c, h, lo, v in prices]
        prices.append((_decimal(bar.close), _decimal(bar.high), _decimal(bar.low), Decimal(bar.volume)))
    stop = _number(lot.stop)
    if not entry > stop > 0 or anchor <= stop:
        return None
    closes, highs, lows, volume = zip(*prices, strict=True)
    high, low, close = max(highs), min(lows), closes[-1]
    distance = anchor - stop
    moves = (close - entry, close - closes[-2], close - high, close - low, entry - anchor)
    ratio = (volume[-1] + 1) / (sum(volume[:-1]) / 4 + 1)
    return (*(m / distance for m in moves), 100 * (entry - stop) / entry,
            (close - low) / (high - low) - Decimal(".5"), ratio.ln())


class Pair(NamedTuple):
    features: tuple
    hold: Decimal | None
    early: Decimal | None

    def inputs(self, model):
        x = list(self.features)
        _require(len(x) == 8 and model in _MODELS and all(v.is_finite() for v in x), "Invalid holding inputs")
        if model.startswith("distance"):
            _require(0 <= x[5] <= 10, "Stop distance outside the prespecified range")
            x[5] -= 5
        return tuple(max(Decimal(-5), min(Decimal(5), v)) for v in x)

    def label(self, model):
        if self.hold is None or self.early is None:
            return None

        def utility(value):
            return value * Decimal("1.5") if model.endswith("downside") and value < 0 else value

        return utility(self.hold) - utility(self.early)


@research_arithmetic()
def paired_paths(signal, period, row, terms, plan, view_at, *, coverage=None):
    """Fork a still-open lot only after its fifth own-date mark. Never consume a future correction."""
    def skipped(reason):
        if coverage is not None:
            coverage[reason] += 1

    if not plan["quantity"]:
        return skipped("unallocated")
    held = HorizonPosition(row, signal, period, terms, plan, row["levels"])
    for day in period[:5]:
        view = view_at(day)
        if view is None:
            return skipped("pending")
        result = held.advance(view)
        if result["status"] != "holding":
            if result["status"] == "completed":
                verify_funded(held, result)
            return skipped(result["status"])
    x = observe(held)
    if x is None:
        return skipped("ineligible")
    early = deepcopy(held)
    early.request_review()
    values = [None, None]
    for day in period[5:]:
        view = view_at(day)
        if view is None:
            break
        for k, p in enumerate((held, early)):
            if p._done:
                continue
            result = p.advance(view)
            if result["status"] == "completed":
                verify_funded(p, result)
                values[k] = 10000 * (p.proceeds - p.cost) / p.cost
        if held._done and early._done:
            break
    return Pair(x, *values)


@dataclass(frozen=True)
class Snapshot:
    support: dict
    mean: Decimal | None
    coefficients: dict

    @property
    def ready(self):
        return self.support["ready"]

    def predict(self, name, x):
        if not self.ready:
            return None
        values = Pair(x, None, None).inputs(name)
        return sum(a * b for a, b in zip(self.coefficients[name], (_ONE, *values), strict=True))


class Annual:
    """Freeze by signal year. A closed exit alone cannot release a training window."""

    def __init__(self):
        self.pending = deque()
        self.models = {k: Ridge(8) for k in _MODELS}
        self.signs = {k: set() for k in _MODELS}
        self.snapshots = {}
        self.last_due = self.last_signal = None

    def stage(self, day, due, observations):
        _require(day < due and (self.last_signal is None or day > self.last_signal)
                 and (not self.pending or due > self.pending[-1][0]), "Unordered holding pairs")
        self.last_signal = day
        self.pending.append((due, day, tuple(p for p in observations if p.hold is not None and p.early is not None)))

    @research_arithmetic()
    def freeze(self, day):
        if day.year in self.snapshots:
            return self.snapshots[day.year]
        _require(not self.snapshots or max(self.snapshots) < day.year, "Cannot reconstruct an earlier fit")
        cutoff = date(day.year, 1, 1)
        while self.pending and self.pending[0][0] < cutoff:
            due, signal, observations = self.pending.popleft()
            if not observations:
                continue
            self.last_due = due
            for name, model in self.models.items():
                rows = [(p.inputs(name), p.label(name)) for p in observations]
                self.signs[name].update(y > 0 for _, y in rows if y)
                model.add(signal, rows)
        ordinary = self.models["ordinary"]
        support = ordinary.support()
        ready = support["sufficient"] and all(len(s) == 2 for s in self.signs.values())
        beta = {name: model.solve() for name, model in self.models.items()} if ready else {}
        support.update(cutoff=str(cutoff), ready=ready, last_due=str(self.last_due) if self.last_due else None,
                       fit_id=_digest({k: list(map(str, v)) for k, v in beta.items()}) if beta else None)
        frozen = self.snapshots[day.year] = Snapshot(support, ordinary.mean if ready else None, beta)
        return frozen


def _mean(values):
    return float(sum(values) / len(values)) if values else None


class _Scores:
    """Measure ordinary realized gains even when the training objective differs."""

    def __init__(self):
        self.counts = Counter()
        self.before_review = Counter()
        self.errors = {k: [] for k in ("zero", "mean", "ordinary", "distance")}
        self.changes = {k: Counter() for k in _MODELS}
        self.daily = {k: [] for k in _MODELS}

    def add(self, frozen, pairs, skipped=None):
        self.counts["dates"] += 1
        self.before_review.update(skipped or {})
        self.counts["reviews"] += len(pairs)
        self.counts["unknown"] += sum(p.label("ordinary") is None for p in pairs)
        self.counts["at_cap"] += sum(p.features[5] >= 5 for p in pairs)
        if not frozen.ready:
            self.counts["unsupported"] += len(pairs)
            return
        errors = {k: [] for k in self.errors}
        gains = {k: [] for k in self.daily}
        for p in pairs:
            actual = p.label("ordinary")
            predictions = {k: frozen.predict(k, p.features) for k in _MODELS}
            predictions.update(zero=_ZERO, mean=frozen.mean)
            if actual is not None:
                for k, values in errors.items():
                    values.append(abs(actual - predictions[k]))
            for k, v in self.changes.items():
                requested = predictions[k] < 0
                v["requests"] += requested
                base = "downside" if k == "distance_downside" else "ordinary"
                changed = requested != (predictions[base] < 0)
                v["different"] += changed
                if actual is None:
                    v["unknown"] += requested
                    v["changed_unknown"] += changed
                    continue
                gain = -actual if requested else _ZERO
                if requested:
                    v["better" if gain > 0 else "worse" if gain < 0 else "tied"] += 1
                if changed:
                    delta = -actual if requested else actual
                    v["changed_better" if delta > 0 else "changed_worse" if delta < 0 else "changed_tied"] += 1
                gains[k].append(gain)
        for name, values in errors.items():
            if values:
                self.errors[name].append(_mean(values))
        for name, values in gains.items():
            if values:
                self.daily[name].append(_mean(values))

    def report(self):
        keys = ("requests", "better", "worse", "tied", "unknown", "different", "changed_better",
                "changed_worse", "changed_tied", "changed_unknown")
        return {**{k: self.counts[k] for k in ("dates", "reviews", "unsupported", "unknown", "at_cap")},
                "proposals": self.counts["reviews"] + self.before_review.total(),
                "before_review": {k: self.before_review[k] for k in
                                  ("pending", "unallocated", "unfilled", "completed", "unresolved", "ineligible")},
                "scored_dates": len(self.errors["zero"]),
                "mean_absolute_error_bps": {k: _mean(v) for k, v in self.errors.items()},
                "policies": {k: {**{key: c[key] for key in keys}, "net_change_bps": _mean(self.daily[k]),
                                 "paired": paired_uncertainty(self.daily[k], [0.] * len(self.daily[k]))
                                 if len(self.daily[k]) <= 10000 else None}
                             for k, c in self.changes.items()}}


class HoldStudy:
    def __init__(self, market, days, terms, start, split, limit, capital, *, exit_windows=False):
        self.capital = capital
        self.market, self.days, self.terms = market, days, terms
        self.start, self.split, self.limit = start, split, limit
        self.fits = {h: {c: Annual() for c in terms} for h in _LENGTH}
        self.periods = {k: {h: {c: _Scores() for c in terms} for h in _LENGTH}
                        for k in ("released", "withheld", "later")}
        self.receipts = []
        self.windows = None
        if exit_windows:
            from .exit_windows import WindowStudy
            self.windows = WindowStudy(self)
        indexes = {d: i for i, d in enumerate(_mature_sessions(market))}

        @lru_cache(maxsize=91)
        def view(day):
            return (market.at(indexes[day]).market(market.min_turnover, selector=market.selector)
                    if day in indexes else None)

        self.view = view

    @research_arithmetic()
    def record(self, i, horizon, projections):
        day = self.days[i]
        length = _LENGTH[horizon]
        period = self.days[i + 1:i + length + 1]
        if len(period) < length:
            return
        for cost, fit in self.fits[horizon].items():
            snapshot = fit.freeze(day)
            pairs, evidence, skipped = [], [], Counter()
            for row, _, sizes, *_ in projections:
                p = paired_paths(day, period, row, self.terms[cost], sizes[cost], self.view, coverage=skipped)
                if p is not None:
                    pairs.append(p)
                    evidence.append([row["ticker"], list(map(str, p.features)), str(p.hold), str(p.early)])
            _require(skipped.total() + len(pairs) == len(projections), "Unreconciled review coverage")
            fit.stage(day, period[-1], pairs)
            if self.windows is not None:
                self.windows.record(i, horizon, cost, pairs)
            self.receipts.append(_digest([str(day), horizon, cost, snapshot.support, evidence]))
            if day >= self.start:
                section = "later" if day >= self.split else "released" if period[-1] < self.split else "withheld"
                self.periods[section][horizon][cost].add(snapshot, pairs, skipped)

    @research_arithmetic()
    def finish(self, schedule, control, funding):
        from .hold_accounts import compare
        self.view.cache_clear()
        funded, count, history, details = compare(self, schedule, control, funding)
        result = {k: control[k] for k in ("context", "study_id", "currency", "initial_capital", "synthetic",
                                          "verified_accuracy", "trading_authority", "automatic_promotion")}
        result.update(kind="hold_review", method="fifth-close-v1", reservation_id=control["comparison_id"],
                      cash_from=str(self.start), release_before=str(self.split), control_count=count,
                      pairs_id=_digest(self.receipts), history_id=history, funded=funded,
                      support={h: {c: {str(y): snap.support for y, snap in fit.snapshots.items()}
                                   for c, fit in group.items()} for h, group in self.fits.items()},
                      periods={k: {h: {c: scorer.report() for c, scorer in group.items()}
                                   for h, group in table.items()} for k, table in self.periods.items()},
                      limitations=["A request after the fifth close can first execute at a later opening.",
                                   "A missing pair is unknown. Unsupported models retain the original exit.",
                                   "Isolated orders overlap. Only complete accounts have full-period returns.",
                                   "Stop distance and downside variants reuse historical dates. No independent accuracy."])
        result["review_id"] = _digest(result)
        result.update(last_reviews=details, details_id=_digest(details))
        return result


def checked_hold(report):
    data = report.get("hold_review")
    control = report.get("cash_reservations")
    _require(isinstance(data, dict) and isinstance(control, dict)
             and data.get("kind") == "hold_review" and data.get("method") == "fifth-close-v1"
             and data.get("control_count") == 16 and data.get("reservation_id")
             and data["reservation_id"] == control.get("comparison_id")
             and data.get("context") == report.get("context") and data.get("study_id") == report.get("study_id")
             and all(data.get(k) is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority"))
             and isinstance(data.get("last_reviews"), list) and data.get("details_id") == _digest(data["last_reviews"])
             and data.get("review_id") == _digest({k: v for k, v in data.items()
                                                   if k not in ("review_id", "last_reviews", "details_id")}),
             "Changed fifth-close review")
    return data
