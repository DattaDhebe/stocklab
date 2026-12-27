"""Keep a parallel historical sample for exits observed before a price interruption."""

from collections import Counter, deque

from .horizon_interruptions import interrupt
from .horizon_metrics import summarize
from .horizon_recovery_metrics import RecoveryMetrics
from .horizon_walk import WalkForward
from .validation import _digest


class Recovery:
    """The full-window comparison and the price history supplied to it stay untouched."""

    def __init__(self, limit):
        self.walk = WalkForward()
        self.metrics = RecoveryMetrics()
        self.preview = []
        self.records = deque(maxlen=limit)
        self.identifiers = []
        self.changes = Counter()
        self.extra = {"normal": [], "doubled": []}
        self.expanded = {"normal": [], "doubled": []}

    def begin(self, day):
        self.walk.begin(day)
        self.preview.clear()

    def project(self, rank, row, direction, prior, forecast, earlier):
        """Compare confirmations before learning whether this listing has any future gaps."""
        refit = self.walk.project(direction, prior, forecast)
        old = earlier.models["score"]["judgment"] if earlier.models else "abstained"
        new = refit.models["score"]["judgment"] if refit.models else "abstained"
        if forecast["judgment"] != "kept":
            change = "original_rejection"
        elif old == "kept":
            change = "retained" if new == "kept" else "removed"
        else:
            change = "added" if new == "kept" else "both_vetoed"
        self.changes[change] += 1
        item = {"signal_date": refit.day.isoformat(), "ticker": row["ticker"], "issuer": row["issuer"],
                "rank": rank, "confirmation": change, "earlier_judgment": old, **refit.report()}
        self.identifiers.append(_digest(item))
        self.preview.append(item)
        return refit

    def observe(self, view, row, period, terms, capital, levels, entry, earlier, refit):
        original = entry["original"]
        forecast = entry["forecast"]
        prefix = None
        if not original["coverage"]["complete"]:
            prefix = interrupt(view, row, earlier.day, period, terms, capital, levels, original)
            # Retain both audits. A disjoint reassignment can hide the original listing's end.
            record = {k: entry[k] for k in ("signal_date", "end_date", "ticker", "issuer", "rank")}
            record.update(prefix, original_exclusion=original["coverage"],
                          earlier=earlier.report(), refit=refit.report())
            self.records.append(record)
            self.identifiers.append(_digest(record))
        outcomes = original if prefix is None else prefix
        for cost in self.expanded:
            observation = (forecast, outcomes[cost], original["benchmark"][cost])
            self.expanded[cost].append(observation)
            if prefix is not None:
                self.extra[cost].append(observation)
        self.walk.record(refit, period[-1], original, pre_gap=prefix)
        self.metrics.add(earlier.day, forecast, earlier, refit, original, prefix)

    def report(self):
        comparison = self.metrics.report()
        return {
            "method": "pre-gap-sales-v1", "comparison": comparison,
            "interrupted": {cost: summarize(rows) for cost, rows in self.extra.items()},
            "expanded": {cost: summarize(rows) for cost, rows in self.expanded.items()},
            "training": self.walk.report(), "confirmation_changes": dict(self.changes),
            "last_projections": self.preview[:self.records.maxlen],
            "details": list(self.records), "details_omitted": comparison["interrupted"] - len(self.records),
            "audit_id": _digest(self.identifiers), "automatic_promotion": False,
            "verified_accuracy": False, "verified_forward": False,
        }
