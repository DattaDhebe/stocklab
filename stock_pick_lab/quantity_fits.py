"""Annual, conditional cost coverage for an order sized at a research close."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import accumulate
from types import MappingProxyType

from .arithmetic import research_arithmetic
from .coverage import decision_gap
from .economics import _GAP, _Terms, _terms
from .evidence import EvidenceMarket, _require
from .history import ForecastHistory
from .horizon_interruptions import _boundary, _isolate
from .horizon_metrics import _check_exit, _check_offer_dates
from .horizon_sale import _simulate, _validate_offer
from .horizon_walk import _TrainingWindow
from .research import protection_levels
from .sale_integrity import check_incomplete
from .validation import _digest

_PERIODS = {"swing": 15, "positional": 90}
_METHOD = "annual-protected-order-costs-v1"


def _exact(value):
    return None if value is None else f"{value.numerator}/{value.denominator}"


def _invoice(rules, amount):
    """Apply compiled charge rules to a potentially recurring rational gross."""
    billed = {}
    for rule in rules:
        base = sum(billed[key] for key in rule.on) if rule.on else amount
        fee = max(Fraction(rule.minimum), Fraction(rule.fixed) + Fraction(rule.rate) * base)
        if rule.maximum is not None:
            fee = min(fee, Fraction(rule.maximum))
        step = Fraction(rule.increment)
        steps, remainder = divmod(fee, step)
        billed[rule.name] = (steps + (remainder * 2 >= step)) * step
    return sum(billed.values(), Fraction())


@research_arithmetic()
def _clearing_weight(ratios, cumulative, close, quantity, terms):
    """Mass with strictly positive proceeds after both legs of the proposed order."""
    basis = Fraction(str(close)) * (1 - Fraction(_GAP)) * quantity * Fraction(terms.scale)
    buy = basis * (1 + Fraction(terms.slip))
    sale = basis * (1 - Fraction(terms.slip))
    schedule = terms.charges
    if not schedule:
        rate = Fraction(str(terms.bps)) / 2
        factor = Fraction(terms.multiple, 10000)
        debit = buy * (1 + factor * (rate + Fraction(str(terms.buy_tax_bps))))
        credit = sale * (1 - factor * (rate + Fraction(str(terms.sell_tax_bps))))
        return cumulative[-1] - cumulative[bisect_right(ratios, debit / credit)]

    # Reserve the more expensive of a separate and a joint session invoice,
    # as in _reservation_cost. Stress scales each already-rounded invoice.
    session = _invoice(schedule.session, buy)
    debit = buy + terms.multiple * (_invoice(schedule.buy, buy) + session)

    def fees(amount):
        charge = _invoice(schedule.sell, amount)
        if schedule.session:
            charge += max(_invoice(schedule.session, amount), _invoice(schedule.session, buy + amount) - session)
        return terms.multiple * charge

    if all(not line.rate for line in schedule.sell + schedule.session):
        hurdle = (debit + fees(sale)) / sale
        return cumulative[-1] - cumulative[bisect_right(ratios, hurdle)]

    # Rounded fees are nondecreasing, but net receipts can fall at a fee
    # step. Bound both ends before accepting or rejecting an entire range.
    def weight(start, stop):
        if start == stop:
            return Fraction()
        low, high = ratios[start] * sale, ratios[stop - 1] * sale
        if high <= debit + fees(low):
            return Fraction()
        if stop == start + 1 or low > debit + fees(high):
            return cumulative[stop] - cumulative[start]
        middle = (start + stop) // 2
        return weight(start, middle) + weight(middle, stop)

    return weight(bisect_right(ratios, debit / sale), len(ratios))


@dataclass(frozen=True, slots=True)
class Estimate:
    """An unavailable estimate can never be mistaken for a probability of zero."""

    probability: Fraction | None
    _annual: str
    _day: date
    _quantity: int
    _multiple: int
    _rise: Decimal | None
    _coverage: Fraction | None
    _reasons: tuple[str, ...]

    def report(self):
        stats = json.loads(self._annual)
        return {
            **{key: stats[key] for key in ("name", "year", "through", "training_years", "completed",
                                           "distinct_dates", "rises", "non_rises", "pool_id")},
            "signal_date": self._day.isoformat(), "quantity": self._quantity, "cost_multiple": self._multiple,
            "rise_probability": float(self._rise) if self._rise is not None else None,
            "rise_probability_exact": _exact(Fraction(self._rise)) if self._rise is not None else None,
            "coverage_fraction": float(self._coverage) if self._coverage is not None else None,
            "coverage_exact": _exact(self._coverage),
            "probability": float(self.probability) if self.probability is not None else None,
            "probability_exact": _exact(self.probability), "reasons": list(self._reasons),
        }


@dataclass(frozen=True, slots=True)
class _Annual:
    year: int
    ratios: tuple[Fraction, ...]
    cumulative: tuple[Fraction, ...]
    blockers: tuple[str, ...]
    summary: str

    def estimate(self, day, close, quantity, terms, rise):
        _require(type(day) is date and day.year == self.year, "Incorrect order training year")
        _require(type(close) in (float, int) and 1e-8 <= close <= 1e12
                 and type(quantity) is int and 1 <= quantity < 2**31, "Invalid order close or size")
        _require(rise is None or (type(rise) is Decimal and rise.is_finite() and 0 <= rise <= 1
                                  and -1300 <= rise.as_tuple().exponent <= 1300), "Invalid refit rise probability")
        reasons = list(self.blockers)
        if terms.bps is None:
            reasons.append("costs_unknown")
        if rise is None:
            reasons.append("missing_rise")
        probability = fraction = None
        if not reasons:
            mass = _clearing_weight(self.ratios, self.cumulative, close, quantity, terms)
            fraction = mass / self.cumulative[-1]
            probability = Fraction(rise) * fraction
        return Estimate(probability, self.summary, day, quantity, terms.multiple, rise, fraction, tuple(reasons))


def _observation_id(day, end, length, row, sale, reason, ratio):
    """Keep one verified offer, execution and exact price ratio together until the date is admitted."""
    return _digest([day.isoformat(), end.isoformat(), length, row["ticker"], row["issuer"],
                    row["close"], row["volume"], row.get("lot_size"), sale, reason, _exact(ratio)])


class _Builder:
    """Consume complete daily batches in terminal order. Freeze independent annual snapshots."""

    def __init__(self, name, policy=None):
        self.name = name
        self._policy_bound = policy is not None
        self._last_signal = None
        self.digest = _digest([_METHOD, name, policy])
        self.through = None
        self.years = set()
        self.weights = Counter()
        self.states = Counter(completed=0, unresolved=0, skipped=0, unfilled=0)
        self.gaps, self.exclusions, self.screen = Counter(), Counter(), Counter()
        self.dates = self.decisions = self.decision_gaps = self.rises = self.recovered = 0

    def record(self, day, end, rows, gap):
        _require(type(day) is date and type(end) is date and day < end
                 and (self.through is None or self.through < end and self._last_signal < day),
                 "Invalid sale cohort order")
        # Validate the whole date before applying a single date weight.
        tickers = set()
        for row, sale, reason, ratio in rows:
            _require(row["ticker"] not in tickers, "Repeated historical order on one signal date")
            tickers.add(row["ticker"])
            status = sale["status"]
            _require(status in self.states and (status == "completed") == (ratio is not None),
                     "Inconsistent historical sale status")
            if status == "completed":
                _check_exit(sale)
                _require(type(sale["sale_rise"]) is bool and type(ratio) is Fraction and ratio > 0,
                         "Expected a completed price observation")
            else:
                check_incomplete(sale)
                _require("reason" in sale, "Missing historical exclusion")
            _check_offer_dates(sale, day, end)
            # Compact statistical batches lack simulator metadata. A configured
            # pool must receive the full verified receipt for every disposition.
            if self._policy_bound or "entry_day" in sale or "observation_id" in row:
                _require("observation_id" in row and row["observation_id"] == _observation_id(
                    day, end, _PERIODS[self.name], row, sale, reason, ratio),
                    "Changed annual order observation or release")
        self._last_signal = day
        self.through = end
        self.decisions += 1
        if gap:
            self.decision_gaps += 1
            self.screen.update(gap["reasons"])
        batch = []
        completed = sum(sale["status"] == "completed" for _, sale, _, _ in rows)
        if completed:
            self.dates += 1
            self.years.add(day.year)
        for row, sale, reason, ratio in rows:
            status = sale["status"]
            self.states[status] += 1
            if reason:
                self.gaps[reason] += 1
            if status != "completed":
                self.exclusions[sale["reason"]] += 1
            else:
                self.recovered += reason is not None
                if sale["sale_rise"]:
                    self.rises += 1
                    self.weights[ratio] += Fraction(1, completed)
            batch.append([row["ticker"], row["issuer"], reason, status, sale["reason"], sale.get("sale_rise"),
                          _exact(ratio)])
        self.digest = _digest([self.digest, day.isoformat(), end.isoformat(), gap, batch])

    def freeze(self, year):
        _require(not self.through or self.through.year < year, "Maturity overlaps the order year")
        completed = self.states["completed"]
        blocked = []
        if completed < 300:
            blocked.append("fewer_than_300_sales")
        if self.dates < 120:
            blocked.append("fewer_than_120_dates")
        if not self.rises:
            blocked.append("no_rises")
        if self.rises == completed:
            blocked.append("no_non_rises")
        ratios = tuple(sorted(self.weights))
        cumulative = tuple(accumulate((self.weights[r] for r in ratios), initial=Fraction()))
        summary = {
            "name": self.name, "year": year, "pool_id": _digest([self.digest, year]),
            "training_years": sorted(self.years), "through": self.through.isoformat() if self.through else None,
            "decision_dates": self.decisions, "decision_gaps": self.decision_gaps, "decision_reasons": self.screen,
            "offers": self.states.total(), "states": self.states, "excluded_by_reason": self.exclusions,
            "gaps": self.gaps.total(), "gap_reasons": self.gaps, "recovered_sales": self.recovered,
            "completed": completed, "distinct_dates": self.dates, "rises": self.rises,
            "non_rises": completed - self.rises, "supported": not blocked, "reasons": blocked,
        }
        return _Annual(year, ratios, cumulative, tuple(blocked), json.dumps(summary, sort_keys=True, allow_nan=False))


def _raw_ratio(view, ticker, levels, sale, terms):
    """Recover the exact trigger before slippage. Never use the rounded gross return."""
    bars = view.series[ticker]
    opening = Fraction(str(bars[date.fromisoformat(sale["entry_day"])].open))
    last = bars[date.fromisoformat(sale["day"])]
    stop, target = levels
    for action in sale["adjustments"]:
        if action["kind"] == "split":
            factor = Fraction(action["numerator"], action["denominator"])
            stop, target = stop / factor, target / factor
        else:
            amount = Fraction(str(action["amount"]))
            stop, target = stop - amount, target - amount
    if sale["reason"] == "time":
        raw = Fraction(str(last.close))
    elif sale["reason"] == "target":
        raw = target
    elif sale["reason"] in ("target_retry", "stop"):
        raw = min(Fraction(str(last.open)), target if sale["reason"] == "target_retry" else stop)
    else:
        raise ValueError("Unsupported historical sale mechanism")
    ratio = raw * sale["exit_quantity"] / (opening * sale["quantity"])
    slip = Fraction(terms.slip)
    _require(float(raw) == sale["attempts"][-1]["raw"]
             and sale["sale_rise"] == (ratio * (1 - slip) > 1 + slip), "Inconsistent historical sale price")
    return ratio


@research_arithmetic()
def _settle(view, row, levels, day, period, terms, capital, retry):
    _validate_offer(row, terms, levels)
    _require(terms.multiple == 1, "Annual order samples use ordinary costs")
    window = _TrainingWindow(view, row, period, {"normal": terms}, capital, levels, retry)
    audit = window._coverage
    window.check_path(day, period[-1], audit)
    boundary = None
    if not audit["complete"]:
        isolated, audit = _isolate(view, row, day, period, audit)
        if isolated is not view:
            window = _TrainingWindow(isolated, row, period, {"normal": terms}, capital, levels, retry)
            view = isolated
        boundary = _boundary(view.evidence, row["ticker"], period, date.fromisoformat(audit["first_gap"]))
    sale = _simulate(window.view, dict(row), day, period, terms, capital, levels, interrupt_at=boundary,
                     retry_after_receipt=retry)
    ratio = None
    if sale["status"] == "completed":
        _check_exit(sale)
        exit_day = date.fromisoformat(sale["day"])
        _require(terms.bps is not None and levels[0] >= Fraction(str(row["close"])) * Fraction(9, 10)
                 and sale["entry_day"] == period[0].isoformat() and exit_day in period
                 and (sale["reason"] != "time" or exit_day == period[-1])
                 and (boundary is None or exit_day < boundary[0]),
                 "Historical sale outside the observable window")
        window.check(day, period[-1], "normal", sale)
        ratio = _raw_ratio(view, row["ticker"], levels, sale, terms)
    else:
        window.check_incomplete("normal", sale, boundary)
    reason = audit["reason"]
    receipt = _observation_id(day, period[-1], len(period), row, sale, reason, ratio)
    return dict(row, observation_id=receipt), sale, reason, ratio


def _screen(market, index):
    candidates = market.candidates(index)
    watches = [r for r in candidates if r["status"] == "WATCH"]
    bars = market.signal_series(index) if watches else {}
    offers = []
    for row in watches:
        history = bars[row["ticker"]]
        levels = protection_levels([history[d] for d in market.sessions[index - 14:index + 1]],
                                   3 if market.selector == "full" else 2)
        _require(tuple(map(float, levels)) == (row["stop"], row["target"]), "Inconsistent order protection")
        # The queue spans up to 90 sessions. Retain only fields used by the independent simulator.
        offer = {k: row[k] for k in ("ticker", "issuer", "status", "close", "volume")}
        offer["lot_size"] = row.get("lot_size", market.lot_size)
        offers.append((offer, levels))
    return offers, decision_gap(market, index, candidates, len(offers))


@dataclass(frozen=True, slots=True)
class _Pools:
    _days: frozenset[date]
    _terms: _Terms
    _snapshots: MappingProxyType
    _retry: bool
    pool_id: str

    def estimate(self, name, day, close, quantity, terms, rise) -> Estimate:
        _require(type(name) is str and name in _PERIODS and type(day) is date and day in self._days,
                 "Expected a scheduled order date and horizon")
        _require(isinstance(terms, _Terms) and type(terms.multiple) is int and terms.multiple in (1, 2)
                 and replace(terms, multiple=1) == self._terms, "Inconsistent order cost terms")
        return self._snapshots[name, day.year].estimate(day, close, quantity, terms, rise)

    def report(self):
        result = {"method": _METHOD, "pool_id": self.pool_id, "retry_after_receipt": self._retry,
                  "ordinary_sales": 0, "gaps": 0, "verified_accuracy": False, "automatic_promotion": False}
        for name, length in _PERIODS.items():
            years = {str(year): json.loads(pool.summary)
                     for (key, year), pool in self._snapshots.items() if key == name}
            last = years[max(years, key=int)] if years else {}
            result[name] = {"horizon_sessions": length, "by_signal_year": years,
                            "ordinary_sales": last.get("completed", 0), "gaps": last.get("gaps", 0)}
            result["ordinary_sales"] += result[name]["ordinary_sales"]
            result["gaps"] += result[name]["gaps"]
        return result


@research_arithmetic()
def build_pools(market, history, *, retry_after_receipt=False):
    """Scan each earlier decision vintage once, sharing pending offers across horizons."""
    _require(isinstance(market, EvidenceMarket) and isinstance(history, ForecastHistory)
             and history.horizon_models_id, "Supply a verified horizon forecast history")
    _require(type(retry_after_receipt) is bool, "Expected an explicit target retry timing flag")
    history.check_horizon_calendar(market)
    dates, capital = market.sessions, history.study_capital
    scheduled = frozenset(dates[i] for i in history._schedule)
    years = sorted({day.year for day in scheduled})
    terms = _terms(market, None, capital)
    policy = [market.exchange, market.selector, market.min_turnover, market.unit_scale, market.lot_size,
              terms.report(), capital, retry_after_receipt]
    builders = {name: _Builder(name, policy) for name in _PERIODS}
    snapshots, pending = {}, {}
    first = market.lookback - 1
    limit = bisect_left(dates, date(years[-1], 1, 1)) if years else 0
    i = first
    for year in years:
        cutoff = bisect_left(dates, date(year, 1, 1))
        while i < cutoff:
            if i + min(_PERIODS.values()) < limit:
                pending[i] = _screen(market, i)
            view = None
            for name, length in _PERIODS.items():
                start = i - length
                if start < first:
                    continue
                offers, gap = pending[start]
                if offers and view is None:
                    view = market.at(i).market(market.min_turnover, selector=market.selector)
                    _require(view.evidence.cutoff == view.evidence.standard_decision,
                             "Expected an original order maturity decision")
                period = dates[start + 1:i + 1]
                batch = [_settle(view, row, levels, dates[start], period, terms, capital, retry_after_receipt)
                         for row, levels in offers]
                builders[name].record(dates[start], dates[i], batch, gap)
            pending.pop(i - max(_PERIODS.values()), None)
            i += 1
        for name, builder in builders.items():
            snapshots[name, year] = builder.freeze(year)
    digest = _digest([_METHOD, policy, [pool.summary for pool in snapshots.values()]])
    return _Pools(scheduled, terms, MappingProxyType(snapshots), retry_after_receipt, digest)
