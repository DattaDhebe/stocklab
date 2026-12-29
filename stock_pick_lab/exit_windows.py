"""Compare two release windows without changing the original annual exit study."""

from collections import Counter, deque
from copy import deepcopy

from .cash_reservations import _LENGTH
from .economics import _mature_sessions
from .evidence import _require
from .hold_review import checked_hold
from .rolling_exit import Rolling
from .validation import _digest, paired_uncertainty


def _table(factory):
    return {h: {c: factory(h) for c in ("normal", "doubled")} for h in _LENGTH}


class _Decisions:
    def __init__(self):
        self.totals = Counter()
        self.gains = []

    def score(self, frozen, pairs, reviewed):
        counts = self.totals
        counts["reviews"] += len(pairs)
        apply = frozen.ready and (not reviewed or frozen.approved)
        counts["unsupported"] += 0 if apply else len(pairs)
        values = []
        for p in pairs:
            request = apply and frozen.predict(p.features) < 0
            counts["requests"] += request
            actual = p.label("ordinary")
            if actual is None:
                counts["unknown"] += 1
                counts["unknown_requests"] += request
            else:
                if request:
                    counts["better" if actual < 0 else "worse" if actual > 0 else "tied"] += 1
                if frozen.ready:
                    values.append(-actual if request else 0)
        if values:
            self.gains.append(float(sum(values) / len(values)))

    def report(self):
        n = len(self.gains)
        return {**{k: self.totals[k] for k in ("reviews", "unsupported", "requests", "better", "worse", "tied",
                                                "unknown", "unknown_requests")},
                "scored_dates": n, "change_bps": sum(self.gains) / n if n else None,
                "paired": paired_uncertainty(self.gains, [0.] * n) if n <= 10000 else None}


class WindowStudy:
    def __init__(self, original):
        self.original = original
        self.elapsed = min(len(original.days), len(_mature_sessions(original.market)))
        self.fits = _table(lambda h: Rolling(original.days, _LENGTH[h]))
        self.by_signal = _table(lambda h: {})
        self.scores = {stage: _table(lambda h: {name: _Decisions() for name in ("rolling", "reviewed")})
                       for stage in ("released", "withheld", "later")}
        self.receipts = []
        self.details = deque(maxlen=original.limit)
        self.swing = {}
        self.funded = None

    def capture(self, index, offers):
        # Save the swing choice even if the other horizon had no forecast.
        _require(index not in self.swing, "Duplicate swing signal")
        self.swing[index] = offers

    def record(self, index, horizon, cost, pairs):
        study = self.original
        due = index + _LENGTH[horizon]
        if due >= self.elapsed:
            return
        day = study.days[index]
        frozen = self.fits[horizon][cost].push(index, pairs)
        row = {"signal_date": str(day), "horizon": horizon, "costs": cost, "status": frozen.status,
               "support": frozen.support, "halves": list(frozen.halves)}
        self.receipts.append(_digest(row))
        if day >= study.start:
            self.by_signal[horizon][cost][day] = frozen
            stage = "later" if day >= study.split else "released" if study.days[due] < study.split else "withheld"
            for name, scores in self.scores[stage][horizon][cost].items():
                scores.score(frozen, pairs, name == "reviewed")
            self.details.append(row)

    def report(self, original):
        _require(self.funded is not None, "Missing exit window accounts")
        data = {k: original[k] for k in ("context", "study_id", "currency", "initial_capital", "synthetic",
                                         "cash_from", "release_before", "automatic_promotion",
                                         "trading_authority", "verified_accuracy")}
        counts = {}
        for h, costs in self.by_signal.items():
            counts[h] = {}
            for cost, dated in costs.items():
                labels = Counter(v.status for v in dated.values())
                counts[h][cost] = {"signals": len(dated), "ready": len(dated) - labels["no_fit"],
                                   **{k: labels[k] for k in ("no_fit", "short_history", "unknown_recent",
                                                            "nonpositive", "approved")}}
        periods = {stage: {h: {cost: {name: item.report() for name, item in rules.items()}
                               for cost, rules in costs.items()} for h, costs in horizons.items()}
                   for stage, horizons in self.scores.items()}
        data.update(self.funded, kind="exit_windows", method="rolling-fifth-close-v1",
                    holding_id=original["review_id"], rolling=counts, periods=periods, fits_id=_digest(self.receipts),
                    limitations=["Each fit uses preceding releases only. A blocked review keeps existing protection.",
                                 "Earlier and expanded schedules overlap. Match dates before comparing balances.",
                                 "Isolated comparisons and account returns cannot verify independent accuracy."])
        data["last_fits"] = list(self.details)
        data["review_id"], data["details_id"] = _identifiers(data)
        return data


def _identifiers(data):
    # Each extra sale list has a full sales_id. Bind its displayed suffix
    # to the detail digest only so truncation cannot alter replay identity.
    core = deepcopy({k: v for k, v in data.items() if k not in ("review_id", "details_id")})
    details = {k: core.pop(k) for k in ("last_fits", "last_reviews")}
    sales = details["sales"] = []
    for window, scopes in core["accounts"].items():
        for scope, groups in scopes.items():
            for group, costs in groups.items():
                for cost, case in costs.items():
                    for rule, row in case["accounts"].items():
                        sales.append([window, scope, group, cost, rule, row["extra"].pop("sales")])
    sales.sort()
    return _digest(core), _digest(details)


def checked_windows(report):
    original = checked_hold(report)
    data = report.get("exit_windows")
    try:
        identifiers = _identifiers(data)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Changed exit window comparison") from exc
    _require(isinstance(data, dict) and data.get("kind") == "exit_windows"
             and data.get("method") == "rolling-fifth-close-v1" and data.get("holding_id") == original["review_id"]
             and all(data.get(k) == original[k] for k in ("context", "study_id", "currency", "synthetic",
                                                          "initial_capital", "cash_from", "release_before"))
             and all(data.get(k) is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority"))
             and all(isinstance(data.get(k), list) for k in ("last_fits", "last_reviews"))
             and identifiers == (data.get("review_id"), data.get("details_id")),
             "Changed exit window comparison")
    return data
