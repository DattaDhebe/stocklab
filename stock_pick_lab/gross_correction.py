"""Measure one change to the return estimate on the same scheduled offers."""

from collections import deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .arithmetic import research_arithmetic
from .evidence import _require
from .gross_metrics import GrossSample
from .horizon_account_metrics import _book_sales
from .sale_labels import _plain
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


def check_estimate(row, day):
    estimate = row.get("gross_estimate")
    models = row["spacing_models"]
    _require(isinstance(estimate, GrossEstimate)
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


def _samples():
    return {k: GrossSample() for k in ("normal", "doubled")}


class GrossCorrection:
    """Observe losses after voting. All learning stays on the shared spacing calendar."""

    def __init__(self, limit, first_year):
        self._first = first_year
        self._offers = {}
        self._periods = {k: _samples() for k in ("overall", "main", "follow_up")}
        self._years = {}
        self._ids = []
        self._details = deque(maxlen=limit)
        self._observed = 0

    def begin(self, day):
        self._day = day
        if self._first is None:
            self._first = day.year
        if day.year not in self._years:
            self._years[day.year] = _samples()
        self._offers.clear()

    def project(self, item, models, adjustment):
        rank = item["rank"]
        value = GrossEstimate(self._day, item["ticker"], item["issuer"], rank,
                              models["original"]["gross"] if models else None,
                              adjustment, item["status"] == "adjusted")
        record = {k: item[k] for k in (
            "signal_date", "ticker", "issuer", "rank", "scheduled_end", "status", "annual_positive",
            "training_reserved", "training_sales", "training_dates", "training_through")}
        record.update(joint_positive=item["annual_positive"] and models["spaced"]["judgment"] == "kept",
                      original=_plain(value.original) if models else None,
                      adjustment=_plain(adjustment) if models else None,
                      corrected=_plain(value.corrected) if models else None)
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
                period[cost].add(value.original, value.corrected, actual, positive=record["annual_positive"],
                                 joint=record["joint_positive"], active=value.active, status=status)
            outcomes[cost] = {"status": status, "actual": _plain(actual) if actual is not None else None}
        self._observed += 1
        self._details.append(dict(record, outcomes=outcomes))

    def report(self):
        def summarize(groups):
            return {str(period): {k: sample.report() for k, sample in costs.items()}
                    for period, costs in groups.items()}

        return {
            "method": "spaced-gross-return-v1", "warmup_year": self._first,
            "main_years": [self._first + 1, self._first + 2], "follow_up_year": self._first + 3,
            "comparison": {**summarize(self._periods), "by_signal_year": summarize(self._years)},
            "projection_digest": _digest(self._ids), "details": list(self._details),
            "details_omitted": self._observed - len(self._details),
            "last_projections": [item for _, item in self._offers.values()][:self._details.maxlen],
            "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        }


def match_returns(offers, books):
    """Score both estimates on each account's own price returns, excluding distributions."""
    matched = {}
    for method in ("spaced", "gross_fit"):
        book = books[method]
        sample = GrossSample()
        for (key, sale), actual in zip(_book_sales(book).items(), book.price_returns, strict=True):
            row = offers.get(key)
            _require(row and type(sale.get("rank")) is int and type(row.get("rank")) is int
                     and 1 <= row["rank"] == sale["rank"] <= 3
                     and row["original"] == row["spaced"] == row["gross_fit"] == "kept",
                     "Funded return lacks a unique confirmed sale")
            _require(type(actual) is Decimal and actual.is_finite() and (actual > 0) is sale["sale_rise"],
                     "Gross return contradicts the funded sale")
            estimate = row["gross_estimate"]
            sample.add(estimate.original, estimate.corrected, actual, positive=True, joint=True,
                       active=estimate.active, status="completed")
        matched[method] = sample.report()
    return matched
