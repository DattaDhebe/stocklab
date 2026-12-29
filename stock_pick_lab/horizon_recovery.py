"""Keep a parallel historical sample for exits observed before a price interruption."""

from collections import Counter, deque

from .forecast_deviation import ForecastDeviation
from .horizon_interruptions import _isolate, interrupt
from .horizon_metrics import summarize
from .horizon_recovery_metrics import RecoveryMetrics
from .horizon_walk import WalkForward, _TrainingWindow
from .positive_feedback import Feedback
from .rsi_metrics import Momentum
from .training_spacing import TrainingSpacing
from .validation import _digest


class Recovery:
    """The full-window comparison and the price history supplied to it stay untouched."""

    def __init__(self, limit, *, rsi_momentum=False, positive_feedback=False, first_signal_year=None,
                 forecast_deviation=False, training_spacing=False, gross_correction=False, stop_correction=False,
                 recency=False, breadth_gap=False):
        self.rsi = Momentum(limit) if rsi_momentum else None
        self.feedback = Feedback(limit, first_signal_year) if positive_feedback else None
        self.deviation = ForecastDeviation(limit, first_signal_year) if forecast_deviation else None
        self.spacing = (TrainingSpacing(limit, first_signal_year, gross_correction=gross_correction,
                                        stop_correction=stop_correction, recency=recency, breadth_gap=breadth_gap)
                        if training_spacing or gross_correction or stop_correction or recency or breadth_gap else None)
        self.walk = WalkForward(fit=self.rsi.fit if self.rsi else None)
        self.metrics = RecoveryMetrics()
        self.preview = []
        self.records = deque(maxlen=limit)
        self.identifiers = []
        self.changes = Counter()
        self.extra = {"normal": [], "doubled": []}
        self.expanded = {"normal": [], "doubled": []}

    def begin(self, day, *, breadth=None):
        if self.spacing:
            self.spacing.begin(day, breadth=breadth)
        self.walk.begin(day)
        if self.rsi:
            self.rsi.begin(day)
        if self.feedback:
            self.feedback.begin(day)
        if self.deviation:
            self.deviation.begin(day)
        self.preview.clear()

    def project(self, rank, row, direction, prior, forecast, earlier, *, indicator=None, scheduled_end=None,
                levels=None):
        """Compare confirmations before learning whether this listing has any future gaps."""
        refit = self.walk.project(direction, prior, forecast)
        if self.rsi:
            self.rsi.project(rank, row, forecast, refit, indicator)
        if self.feedback:
            self.feedback.project(rank, row, forecast, refit)
        if self.deviation:
            self.deviation.project(rank, row, forecast, refit)
        if self.spacing:
            self.spacing.project(rank, row, forecast, refit, scheduled_end, levels=levels)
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

    def observe(self, view, row, period, terms, capital, levels, entry, earlier, refit, *,
                retry_after_receipt=False, window=None):
        original = entry["original"]
        original_view = view
        forecast = entry["forecast"]
        prefix = None
        if not original["coverage"]["complete"]:
            prefix = interrupt(view, row, earlier.day, period, terms, capital, levels, original,
                               retry_after_receipt=retry_after_receipt)
            view, _ = _isolate(view, row, earlier.day, period, original["coverage"])
            window = None
            # Retain both audits. A disjoint reassignment can hide the original listing's end.
            record = {k: entry[k] for k in ("signal_date", "end_date", "ticker", "issuer", "rank")}
            record.update(prefix, original_exclusion=original["coverage"],
                          earlier=earlier.report(), refit=refit.report())
            self.records.append(record)
            self.identifiers.append(_digest(record))
        outcomes = original if prefix is None else prefix
        if view is not None and window is None:
            window = _TrainingWindow(view, row, period, terms, capital, levels, retry_after_receipt,
                                     original_view=original_view)
        for cost in self.expanded:
            observation = (dict(forecast, signal_date=earlier.day.isoformat()), outcomes[cost],
                           original["benchmark"][cost])
            self.expanded[cost].append(observation)
            if prefix is not None:
                self.extra[cost].append(observation)
        extra = self.rsi.observe(entry["rank"], period[-1], outcomes, prefix is not None) if self.rsi else None
        self.walk.record(refit, period[-1], original, pre_gap=prefix, extra_feature=extra, window=window)
        self.metrics.add(earlier.day, forecast, earlier, refit, original, prefix)
        if self.feedback:
            self.feedback.observe(entry["rank"], period[-1], outcomes, prefix is not None)
        if self.deviation:
            self.deviation.observe(entry["rank"], period[-1], outcomes, prefix is not None)
        if self.spacing:
            self.spacing.observe(entry["rank"], period[-1], outcomes, prefix is not None)
        return outcomes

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
