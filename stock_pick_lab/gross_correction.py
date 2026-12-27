"""Measure one change to the return estimate on the same scheduled offers."""

from collections import deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from math import isfinite

from .arithmetic import research_arithmetic
from .evidence import _require
from .gross_metrics import GrossSample
from .horizon_account_metrics import _book_sales
from .sale_labels import _plain
from .stop_return_metrics import StopSample
from .validation import _digest


@dataclass(frozen=True)
class GrossEstimate:
    day: date
    ticker: str
    issuer: str
    rank: int
    original: Decimal | None
    adjustment: Decimal
    active: bool

    def __post_init__(self):
        _require(type(self.day) is date and type(self.rank) is int and 1 <= self.rank <= 3
                 and type(self.active) is bool and (not self.active or self.original is not None)
                 and (self.active or self.adjustment == 0), "Invalid return forecast schedule")
        for value in (self.adjustment,) if self.original is None else (self.original, self.adjustment):
            _require(type(value) is Decimal and value.is_finite() and value.adjusted() <= 308
                     and value.as_tuple().exponent >= -1300, "Invalid return estimate")

    @property
    @research_arithmetic()
    def corrected(self):
        # A linear projection can extend beyond the feasible range of sale
        # prices. Retain it for error measurement even when it fails on costs.
        with localcontext(prec=1700):
            return self.original + self.adjustment if self.original is not None else None


@dataclass(frozen=True)
class StopPlan:
    """Original signal prices, before any opening fill, revision or cash allocation."""

    close: Fraction
    stop: Fraction

    def __post_init__(self):
        _require(type(self.close) is type(self.stop) is Fraction and 0 < self.stop < self.close,
                 "Expected an original positive stop below the close")

    @classmethod
    def from_offer(cls, row, levels):
        _require(type(levels) is tuple and len(levels) == 2 and all(type(p) is Fraction for p in levels)
                 and all(type(row.get(k)) in (int, float) and isfinite(row[k]) for k in ("close", "stop", "target")),
                 "Missing or invalid signal stop plan")
        stop, target = levels
        plan = cls(Fraction(str(row["close"])), stop)
        _require(3 * plan.close == 2 * stop + target
                 and (row["stop"], row["target"]) == (float(stop), float(target)),
                 "Changed stop plan or signal close")
        return plan

    @property
    def width(self):
        return (self.close - self.stop) / self.close

    @research_arithmetic()
    def scale(self, value, *, to_units=False):
        # Keep the original ATR fraction until the conversion. One fixed
        # precision boundary keeps the regression sums bounded on long walks.
        scaled = Fraction(value) / self.width if to_units else Fraction(value) * self.width
        return Decimal(scaled.numerator) / scaled.denominator


@dataclass(frozen=True)
class StopEstimate(GrossEstimate):
    plan: StopPlan
    units: Decimal
    percentage: Decimal | None

    @classmethod
    def create(cls, percentage, plan, units):
        return cls(percentage.day, percentage.ticker, percentage.issuer, percentage.rank,
                   percentage.original, plan.scale(units), percentage.active, plan, units, percentage.corrected)

    def __post_init__(self):
        super().__post_init__()
        _require(type(self.plan) is StopPlan and type(self.units) is Decimal and self.units.is_finite()
                 and self.adjustment == self.plan.scale(self.units)
                 and (self.active or self.percentage == self.original), "Inconsistent scaled return forecast")


def check_estimate(row, day, *, stop=False):
    estimate = row.get("gross_estimate")
    models = row["spacing_models"]
    _require(type(estimate) is GrossEstimate
             and (estimate.day, estimate.ticker, estimate.issuer, estimate.rank) ==
             (day, row["ticker"], row["issuer"], row["rank"])
             and estimate.active is row["spacing_active"]
             and row.get("gross_fit") == row["spaced"]
             and estimate.original == (models["original"]["gross"] if models else None),
             "Return estimate does not match the original offer")
    if models:
        _require(type(row.get("expected_gross")) in (float, int, Decimal)
                 and Decimal(str(row["expected_gross"])) == estimate.original,
                 "Changed original gross forecast")
    if stop:
        scaled = row.get("stop_estimate")
        plan = StopPlan.from_offer(row, row.get("levels"))
        _require(type(scaled) is StopEstimate and scaled == StopEstimate.create(estimate, plan, scaled.units)
                 and row.get("stop_fit") == row["spaced"], "Changed stop forecast, vote or original signal")


def _samples(stop):
    return {k: StopSample() if stop else GrossSample() for k in ("normal", "doubled")}


def _add(sample, value, actual, *, positive, joint, status):
    forecasts = (value.original, value.percentage) if isinstance(value, StopEstimate) else (value.original,)
    sample.add(*forecasts, value.corrected, actual, positive=positive, joint=joint,
               active=value.active, status=status)


class GrossCorrection:
    """Observe losses after voting. All learning stays on the shared spacing calendar."""

    def __init__(self, limit, first_year, *, stop=False):
        self._first = first_year
        self._stop = stop
        self._offers = {}
        self._periods = {k: _samples(stop) for k in ("overall", "main", "follow_up")}
        self._years = {}
        self._ids = []
        self._details = deque(maxlen=limit)
        self._observed = 0

    def begin(self, day):
        self._day = day
        if self._first is None:
            self._first = day.year
        if day.year not in self._years:
            self._years[day.year] = _samples(self._stop)
        self._offers.clear()

    def project(self, item, models, adjustment, *, plan=None, percentage=None):
        rank = item["rank"]
        if self._stop:
            value = StopEstimate.create(percentage, plan, adjustment)
        else:
            value = GrossEstimate(self._day, item["ticker"], item["issuer"], rank,
                                  models["original"]["gross"] if models else None,
                                  adjustment, item["status"] == "adjusted")
        record = {k: item[k] for k in (
            "signal_date", "ticker", "issuer", "rank", "scheduled_end", "status", "annual_positive",
            "training_reserved", "training_sales", "training_dates", "training_through")}
        record.update(joint_positive=item["annual_positive"] and models["spaced"]["judgment"] == "kept",
                      original=_plain(value.original) if models else None,
                      adjustment=_plain(value.adjustment) if models else None,
                      corrected=_plain(value.corrected) if models else None)
        if self._stop:
            record.update(signal_close=str(plan.close), signal_stop=str(plan.stop),
                          width=_plain(plan.scale(1)), units=_plain(value.units) if models else None,
                          percentage=_plain(value.percentage) if models else None)
        self._offers[rank] = value, record
        self._ids.append(_digest(record))

    def estimate(self, rank):
        return self._offers[rank][0]

    def observe(self, rank, results):
        value, record = self._offers[rank]
        periods = [self._periods["overall"], self._years[value.day.year]]
        offset = value.day.year - self._first
        if offset in (1, 2, 3):
            periods.append(self._periods["follow_up" if offset == 3 else "main"])
        outcomes = {}
        for cost, (status, sale) in results.items():
            actual = sale[0] if sale is not None else None
            for period in periods:
                _add(period[cost], value, actual, positive=record["annual_positive"],
                     joint=record["joint_positive"], status=status)
            outcomes[cost] = {"status": status, "actual": _plain(actual) if actual is not None else None}
        self._observed += 1
        self._details.append(dict(record, outcomes=outcomes))

    def report(self):
        def summarize(groups):
            return {str(period): {k: sample.report() for k, sample in costs.items()}
                    for period, costs in groups.items()}

        return {
            "method": "stop-scaled-return-v1" if self._stop else "spaced-gross-return-v1",
            "warmup_year": self._first,
            "main_years": [self._first + 1, self._first + 2], "follow_up_year": self._first + 3,
            "comparison": {**summarize(self._periods), "by_signal_year": summarize(self._years)},
            "projection_digest": _digest(self._ids), "details": list(self._details),
            "details_omitted": self._observed - len(self._details),
            "last_projections": [item for _, item in self._offers.values()][:self._details.maxlen],
            "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        }


def match_returns(offers, books, *, stop=False):
    """Score competing estimates on each account's own price returns, excluding distributions."""
    matched = {}
    for method in (("spaced", "gross_fit", "stop_fit") if stop else ("spaced", "gross_fit")):
        book = books[method]
        sample = StopSample() if stop else GrossSample()
        for (key, sale), actual in zip(_book_sales(book).items(), book.price_returns, strict=True):
            row = offers.get(key)
            _require(row and type(sale.get("rank")) is int and type(row.get("rank")) is int
                     and 1 <= row["rank"] == sale["rank"] <= 3
                     and row["original"] == row["spaced"] == row["gross_fit"] == "kept",
                     "Funded return lacks a unique confirmed sale")
            _require(type(actual) is Decimal and actual.is_finite() and (actual > 0) is sale["sale_rise"],
                     "Gross return contradicts the funded sale")
            if stop:
                check_estimate(row, date.fromisoformat(key[0]), stop=True)
            estimate = row["stop_estimate" if stop else "gross_estimate"]
            _add(sample, estimate, actual, positive=True, joint=True, status="completed")
        matched[method] = sample.report()
    return matched
